"""Single-writer offline state machine. Only advance() releases elapsed samples."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from time import perf_counter

import numpy as np

from . import __version__
from .devices.sources import open_source, source_kind
from .markers import AUTOMATIC, marker_table
from .modules import Prediction, Registry
from .performance import Performance
from .parameters import parameters
from .plans import DEFAULT_PLAN, read_plan, sources, validate
from .storage.record import Record

HISTORY_LIMIT = 128
BLOCK_SIZE = 4096


def infer(algorithm, window, reset=False):
    if reset:
        # Same serial worker: a detached prediction must finish before resetting its state.
        algorithm.reset_trial()
    t = perf_counter()
    result = algorithm.predict(window)
    if not isinstance(result, Prediction):
        raise TypeError(f"{type(algorithm).__module__}.predict 应返回 bci.modules.Prediction")
    return result, round(1000 * (perf_counter() - t), 3)


class RunSetup:
    """Prepare exactly the selected sources and modules before opening a recording."""

    def __init__(self, plan, registry, resources):
        self.registry = registry or Registry()
        self.plan = deepcopy(plan)
        validate(self.plan, self.registry)
        self.markers = marker_table(self.plan, self.registry)
        self.sources = sources(self.plan)
        self.trials = []
        for number, item in enumerate(self.sources, 1):
            try:
                source = open_source(item)
                if hasattr(source, "close"):
                    resources.callback(source.close)
                self.trials.append(source)
            except (ValueError, OSError) as exc:
                raise ValueError(f"第 {number} 项：{exc}") from exc
        self.info = info = self.trials[0].info
        self.rate = info.rate
        self.width = round(plan["window_s"] * self.rate)
        self.step = round(plan["step_s"] * self.rate)
        if self.width < 20 or self.step < 1:
            raise ValueError("请检查窗口长度和步长")
        for number, source in enumerate(self.trials, 1):
            if source.info != info or source.dtype != self.trials[0].dtype:
                raise ValueError(f"第 {number} 项采样率、通道、单位、模态、数据类型或候选频率不一致")
            if not 0 <= source.onset < source.sample_count:
                raise ValueError(f"第 {number} 项没有可回放的信号")
            if plan["algorithm"] and source.onset + self.width > source.sample_count:
                raise ValueError(f"第 {number} 项不足一个完整窗口")

        # Match the console when an algorithm override hides frequency-only feedback.
        algorithm = (self.plan["algorithm"] or {}).get("id")
        output = self.registry.entries.get(("algorithms", algorithm), {}).get("output")
        simulated = any(source_kind(item) == "simulated" for item in self.sources)
        self.plan["feedback"] = [entry for entry in self.plan["feedback"]
                                 if self.registry.feedback_enabled(entry["id"], output, simulated)]
        self.versions = {}
        self.parameters = {}
        self.paradigm = self._build("paradigms", self.plan["paradigm"], resources)
        self.algorithm_resources = resources.enter_context(ExitStack())
        self.algorithm = self._new_algorithm()
        self.reuse = callable(getattr(self.algorithm, "reset_trial", None))
        self.outputs = [(entry["id"], self._build("feedback", entry, resources))
                        for entry in self.plan["feedback"]]

    def _build(self, kind, entry, resources):
        if not entry:
            return None
        module = self.registry.create(kind, entry, self.info)
        if hasattr(module, "close"):
            resources.callback(module.close)
        spec = self.registry.entries[kind, entry["id"]]
        key = f"{kind}/{entry['id']}"
        self.versions[key] = spec["version"]
        self.parameters[key] = parameters(spec, entry.get("config", {}))
        return module

    def _new_algorithm(self):
        spec = self.plan["algorithm"]
        if spec:
            spec = dict(spec, config={**spec.get("config", {}), "window_s": self.plan["window_s"]})
        return self._build("algorithms", spec, self.algorithm_resources)


def preflight(plan, registry=None):
    """Check initialization only. Always release modules, including on partial failure."""
    with ExitStack() as resources:
        setup = RunSetup(plan, registry, resources)
        return dict(trials=len(setup.trials), rate=setup.rate, channels=len(setup.info.channels),
                    width=setup.width, step=setup.step, modules=setup.versions, parameters=setup.parameters,
                    markers=setup.markers, reuse_algorithm=setup.reuse, mode="offline", external_output=False)


class Session(RunSetup):
    """Trial, attempt and source trial numbers are one-based. Sample ranges are [start, end)."""

    def __init__(self, plan, output, registry=None, subject="", *, clock_mode="manual"):
        self.summary = None
        self.attempts = []
        self.retired = []
        self.feedback_events = []
        self.recent_markers = deque(maxlen=30)
        self.marker_count = 0
        self.source_marker_count = 0
        self.pending = None
        self.index = 0
        self.attempt = 0
        with ExitStack() as stack:
            super().__init__(plan, registry, stack)
            self.performance = Performance(self.rate, self.step, clock_mode)
            self.retired_resources = stack.enter_context(ExitStack())
            self.cue = round(getattr(self.paradigm, "cue_s", 0) * self.rate)
            self.before = getattr(self.paradigm, "before", ())
            self.prompt_start = self.before[-1].end if self.before else 0
            self.cue += self.prompt_start
            self.rating_duration = round(getattr(self.paradigm, "rating_s", 0) * self.rate)
            self.rest = round(getattr(self.paradigm, "rest_s", 0) * self.rate)
            self._begin()
            self.worker = stack.enter_context(ThreadPoolExecutor(max_workers=1)) if self.algorithm else None
            snapshot = dict(plan=self.plan, subject=subject, modules=self.versions, signal=asdict(self.info),
                            parameters=self.parameters, reuse_algorithm=self.reuse,
                            onset=self.onset, width=self.width, step=self.step,
                            source_kinds=[source_kind(item) for item in self.sources],
                            markers=self.markers, clock=clock_mode, version=__version__,
                            mode="offline", external_output=False)
            self.record = Record(Path(output), self.source, snapshot)
            self.directory = self.record.directory
            self.resources = stack.pop_all()
        try:
            self._announce()
            bind = getattr(self.paradigm, "bind_marker", None)
            if bind:
                bind(self.mark)
        except Exception as exc:
            self.finish("failed", str(exc))
            raise

    @property
    def done(self):
        return self.summary is not None

    @property
    def paused(self):
        return self.phase == "paused"

    @property
    def replay(self):
        """Compatibility for callers inspecting a file trial."""
        return self.source

    def _begin(self, source_start=0):
        self.source = self.trials[self.index]
        self.source_start = source_start
        self.onset = max(0, self.source.onset - source_start)
        self.total = self.source.sample_count - source_start
        self.next_end = self.onset + self.width
        self.trace_limit = max(1, round(10 * self.rate))
        self.trace = np.empty(0, dtype=self.source.dtype)
        self.window_count = 0
        self.last_decision_end = None
        self.marker_start = self.marker_count
        self.onset_pending = source_start == 0 or source_start < self.source.onset
        recorded = getattr(self.source, "recorded_markers", None)
        self.source_markers = recorded() if recorded else iter(())
        self.next_marker = next(self.source_markers, None)
        while self.next_marker and source_start and self.next_marker[0] <= source_start:
            self.next_marker = next(self.source_markers, None)
        self.position = self.clock = 0
        self.windows = []
        self.last_decision = None
        self.invalid = False
        self.component = self.before[0] if self.before else None
        self.phase = "component" if self.component else ("cue" if self.cue else "running")
        self.rating_end = self.rating = None
        every = getattr(self.paradigm, "rating_every", 1)
        self.ask_rating = self.index + 1 == len(self.trials) or (every and (self.index + 1) % every == 0)
        self.rest_end = None
        self.attempt += 1
        self.execution = len(self.attempts) + 1
        self.offset = self.attempts[-1]["end"] if self.attempts else 0
        self.identity = dict(trial=self.index+1, attempt=self.attempt, execution=self.execution)
        self.reset_pending = self.reuse and self.execution > 1
        if self.execution > 1 and not self.reuse and self.algorithm is not None:
            self.algorithm_resources.close()
            self.algorithm = self._new_algorithm()

    def _announce(self):
        self._event("trial_start", phase=self.phase, **self.source.annotations,
                    source_trial=self.sources[self.index]["trial"], source_start=self.source_start)
        if self.component:
            self._event("component", component=asdict(self.component))

    def _advance_intro(self):
        if self.component and self.clock >= self.component.end:
            self.component = next((step for step in self.before if self.clock < step.end), None)
            if self.component:
                self._event("component", component=asdict(self.component))
            elif self.clock < self.cue:
                self.phase = "cue"
                self._event("phase", phase=self.phase)
        if self.phase in ("component", "cue") and self.clock >= self.cue:
            self.phase = "running"
            self._event("phase", phase=self.phase)

    def _event(self, kind, **data):
        row = self.record.event(kind, self.offset+self.position, **self.identity, **data)
        if kind in AUTOMATIC and kind in self.markers:
            if kind != "feedback" or data["status"] == "preview":
                self.mark(kind, data.get("module", data.get("status")))
        return row

    def mark(self, name, value=None):
        """Emit a configured software marker at the current sample boundary."""
        if self.done or self.paused or not isinstance(name, str) or not name.strip():
            raise ValueError(f"当前无法记录 Marker：{name}")
        if name not in self.markers:
            return self._event("annotation", name=name, value=value)
        return self._marker(name, self.position, value)

    def _marker(self, name, position, value=None):
        spec = self.markers[name]
        row = self.record.event("marker", self.offset + position, **self.identity, name=name,
                                code=spec["code"], label=spec["label"], value=value, origin="software")
        self.marker_count += 1
        self.recent_markers.append(row)
        return row

    def _release_markers(self):
        # Keep source codes and labels independent of the current plan's table.
        while self.next_marker and self.next_marker[0] <= self.source_start + self.position:
            if self.onset_pending and self.onset < self.next_marker[0] - self.source_start:
                self._release_onset()
            pos, original = self.next_marker
            row = self.record.event("source_marker", self.offset + pos - self.source_start,
                                    **self.identity, name=original["name"], code=original["code"],
                                    label=original["label"], value=original.get("value"), origin="recording",
                                    source_sample=original["sample"], source_execution=original["execution"])
            self.recent_markers.append(row)
            self.source_marker_count += 1
            self.next_marker = next(self.source_markers, None)
        if self.onset_pending and self.position >= self.onset:
            self._release_onset()

    def _release_onset(self):
        self.onset_pending = False
        if "onset" in self.markers:
            self._marker("onset", self.onset)

    def _retire(self):
        # Detach the old future before making another attempt eligible for feedback.
        if self.pending is not None:
            if not self.pending.cancel():
                self.retired.append((self.pending, self.identity, self.next_end))
                if not self.reuse and not self.pending.done():
                    # Detach only the in-flight instance. Idle retries can close immediately.
                    self.retired_resources.callback(self.algorithm_resources.pop_all().close)
            self.pending = None

    def _collect_late(self):
        still_running = []
        for future, identity, end in self.retired:
            if not future.done():
                still_running.append((future, identity, end))
                continue
            try:
                result, duration = future.result()
                data = dict(inference_ms=duration, **asdict(result))
            except Exception as exc:
                data = dict(error=str(exc))
            self.performance.late += 1
            self.record.event("late_prediction", len(self.record.raw), **identity,
                              start=end-self.width, end=end, **data)
        self.retired = still_running
        if not still_running:
            self.retired_resources.close()

    def _end_attempt(self, status):
        self._retire()
        self.performance.waiting(0)
        row = dict(**self.identity, start=self.offset, end=self.offset+self.position,
                   source_start=self.source_start, source_trial=self.sources[self.index]["trial"],
                   onset=self.onset, **self.source.annotations,
                   status=status, valid=status == "complete" and not self.invalid,
                   invalid=self.invalid, decision=self.last_decision, windows=self.window_count)
        if self.rating_duration and self.ask_rating:
            row["fatigue"] = self.rating
        self._event("trial_end", status=status, valid=row["valid"])
        row["marker_range"] = [self.marker_start, self.marker_count]
        self.attempts.append(row)
        self.record.end_attempt(row)
        if hasattr(self.source, "close"):
            self.source.close()

    def pause(self):
        if not self.done and not self.paused:
            self._event("pause")
            self._end_attempt("interrupted")
            self.phase = "paused"

    def resume(self):
        if not self.paused:
            return
        start = 0 if self.paradigm else self.source_start + self.position
        if start >= self.source.sample_count:
            self.finish()
            return
        self._begin(start)
        self._event("resume")
        self._announce()

    def redo(self):
        if self.done or self.paused or not self.paradigm:
            return
        self._event("redo")
        self._end_attempt("replaced")
        self._begin()
        self._announce()

    def mark_invalid(self):
        if not self.done and not self.paused and not self.invalid:
            self.invalid = True
            self._event("invalid")

    def skip(self):
        if not self.done and not self.paused and self.paradigm:
            self._event("skip")
            self._next("skipped")

    def _next(self, status="complete"):
        self._end_attempt(status)
        if self.index + 1 == len(self.trials):
            self.finish("complete")
            return
        self.index += 1
        self.attempt = 0
        self._begin()
        self._announce()

    def _accept(self):
        pending, self.pending = self.pending, None
        end = self.next_end
        try:
            result, duration = pending.result()
        except Exception as exc:
            self._event("prediction_error", start=end-self.width, end=end, error=str(exc))
            raise
        turnaround = (perf_counter() - self.submitted) * 1000
        row = self._event("prediction", start=end-self.width, end=end, inference_ms=duration,
                          turnaround_ms=round(turnaround, 3), dispatch_lag_samples=self.dispatch_lag,
                          **asdict(result))
        self.performance.accepted(duration, turnaround, self.dispatch_lag * 1000 / self.rate)
        self.window_count += 1
        self.windows.append(row)
        del self.windows[:-HISTORY_LIMIT]
        events = [row]
        self.next_end += self.step
        if result.decision is None:
            return events
        self.last_decision = result.decision
        self.last_decision_end = end
        if "decision" in self.markers:
            self.mark("decision", result.decision)
        if self.paradigm:
            phase = self.paradigm.after_decision(result.decision)
            if phase not in ("feedback", "running"):
                raise ValueError(f"{self.plan['paradigm']['id']}.after_decision 应返回 feedback 或 running")
            self.phase = phase
            events.append(self._event("phase", phase=self.phase))
        for name, feedback in self.outputs:
            try:
                payload = feedback(result.decision, self.directory)
                if not isinstance(payload, dict) or not payload.get("kind"):
                    raise ValueError(f"feedback/{name} 应返回含 kind 的预览字典")
            except Exception as exc:
                self._event("feedback", module=name, window_end=end, error=str(exc), status="failed")
                raise
            elapsed = (perf_counter() - self.submitted) * 1000
            event = self._event("feedback", module=name, window_end=end, payload=payload,
                                feedback_ms=round(elapsed, 3), status="preview")
            self.performance.previewed(elapsed)
            self.feedback_events.append(event)
            del self.feedback_events[:-HISTORY_LIMIT]
            events.append(event)
        return events

    def rate_fatigue(self, value):
        if self.phase != "rating" or self.rating is not None:
            return
        if type(value) is not int or not 1 <= value <= 5:
            raise ValueError("疲劳评分应为 1～5 的整数")
        self.rating = value
        self._event("rating", value=value, status="answered")

    def next_tick(self):
        """Advance accelerated replay without skipping a short component or window."""
        if self.pending:
            return self.clock
        if self.component:
            deadline = self.component.end
        elif self.phase == "cue":
            deadline = self.cue
        elif self.phase in ("rest", "rating"):
            deadline = self.rest_end or self.rating_end
        elif self.algorithm and self.phase == "running":
            deadline = self.cue + min(self.total, self.next_end)
        else:
            deadline = self.cue + self.total
        return min(self.clock + self.step, deadline)

    def _after_signal(self):
        if self.rating_duration and self.ask_rating and self.rating_end is None:
            self.phase = "rating"
            self.rating_end = self.clock + self.rating_duration
            self._event("phase", phase=self.phase)
        if self.phase == "rating" and self.rating is None:
            if self.clock < self.rating_end:
                return
            self._event("rating", value=None, status="timeout")
        if self.rest and self.rest_end is None:
            self.phase = "rest"
            self.rest_end = self.clock + self.rest
            self._event("phase", phase=self.phase)
        if not self.rest or self.clock >= self.rest_end:
            self._next()

    def advance(self, position):
        """Clock in samples since the current attempt began, including cue and rest."""
        if self.done or self.paused:
            return []
        try:
            return self._advance(position)
        except Exception as exc:
            self.finish("failed", str(exc))
            raise

    def _advance(self, position):
        if self.retired:
            self._collect_late()
        self.clock = max(self.clock, position)
        self._advance_intro()
        if self.clock < self.cue:
            return []
        stop = min(self.clock-self.cue, self.total)
        while stop > self.position:
            end = min(stop, self.position + BLOCK_SIZE)
            block = self.source.read(self.source_start + self.position, self.source_start + end)
            if block.shape != (end - self.position, len(self.info.channels)):
                raise ValueError("数据源返回的采样点数或通道数不符")
            self.record.append(block)
            self.trace = np.concatenate((self.trace, block[:, 0]))[-self.trace_limit:]
            self.position = end
        self._release_markers()
        if self.algorithm and self.phase == "running":
            self.performance.waiting(max(0, (self.position - self.next_end) // self.step))
        events = self._accept() if self.pending and self.pending.done() else []
        if self.pending is None:
            if self.algorithm and self.phase == "running" and self.next_end <= self.position:
                # Read only released samples. HDF5 slicing gives the worker an independent array.
                end = self.offset + self.next_end
                window = self.record.raw[end-self.width:end]
                self.dispatch_lag = self.position - self.next_end
                self.performance.waiting(self.dispatch_lag // self.step)
                self.submitted = perf_counter()
                self.pending = self.worker.submit(infer, self.algorithm, window, self.reset_pending)
                self.reset_pending = False
            elif self.position == self.total:
                self._after_signal()
        if self.pending is None:
            self.performance.waiting(0)
        return events

    def finish(self, status="stopped", error=None):
        if self.done:
            return
        try:
            if self.execution > len(self.attempts):
                self._end_attempt(status)
        except Exception as exc:
            status, error = "failed", str(exc)
            raise
        finally:
            self.phase = status
            self.summary = dict(status=status, samples=len(self.record.raw),
                                windows=sum(a["windows"] for a in self.attempts),
                                decision=self.last_decision, feedback=self.performance.feedback.count,
                                markers=self.marker_count, source_markers=self.source_marker_count,
                                valid_trials=sum(a["valid"] for a in self.attempts),
                                planned=len(self.trials), attempts=self.attempts, error=error)
            try:
                self.resources.close()
                self._collect_late()
            except Exception as exc:
                self.phase = "failed"
                self.summary.update(status="failed", error=str(exc))
                raise
            finally:
                try:
                    self.record.finish(self.summary, self.performance.report())
                except Exception as exc:
                    self.phase = "failed"
                    self.summary.update(status="failed", error=str(exc))
                    raise
