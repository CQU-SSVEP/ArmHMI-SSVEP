"""Statistics of finished recordings. Read only: recordings are never changed and results stay in memory.

An algorithm that is run again gets the same windows as during the experiment and never sees a target.
"""
from collections import Counter
from contextlib import ExitStack
import csv
from dataclasses import dataclass
import json
from math import log2

import h5py
import numpy as np

from .modules import SignalInfo
from .stimuli import by_frequency, entries, is_correct, outcome, read_stimuli, target_text

RESULTS = {"correct": "正确", "wrong": "错误", "none": "未判定"}
UNDECIDED = "未判定"
SEGMENT_LIMIT = 8_000_000  # values of one trial in a spectrum
LONGEST = 200_000  # samples of one trial in a spectrum
NEIGHBOURS = range(3, 7)  # outside the main lobe of a Hann window, in steps of 1 / duration


@dataclass(frozen=True)
class Trial:
    """One valid trial. outcome is None when it has no target or no classifier ran."""
    record: object
    row: dict
    target: str
    answer: str
    outcome: str | None
    seconds: float | None


@dataclass(frozen=True)
class Summary:
    trials: int
    correct: int
    wrong: int
    undecided: int
    accuracy: float | None
    seconds: float | None
    itr: float | None


def is_test(record):
    return record.snapshot.get("purpose") == "trial"


def signal_info(record):
    """What the modules were told about the signal when it was recorded."""
    saved = record.snapshot.get("signal")
    if not isinstance(saved, dict):
        raise ValueError("记录缺少信号信息")
    return SignalInfo(rate=float(saved["rate"]), channels=tuple(saved["channels"]), unit=str(saved.get("unit", "")),
                      frequencies=tuple(saved.get("frequencies") or ()), modality=saved.get("modality", "generic"))


def valid_rows(record):
    return [row for row in record.attempts if row.get("status") == "complete" and row.get("valid", True)]


def classifies(record, registry):
    """Whether this recording's algorithm names a target. Channel outputs have nothing to compare."""
    algorithm = record.plan.get("algorithm")
    if not algorithm:
        return False
    spec = registry.entries.get(("algorithms", algorithm.get("id")))
    if spec is not None:
        return spec.get("output") != "channels"
    return any(is_correct(row) is not None for row in record.attempts)  # the module is no longer installed


def decision_ends(record):
    """Execution number to the end of the window that gave its last decision, in samples of that execution."""
    ends = {}
    try:
        with (record.directory / "events.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                if '"prediction"' not in line or '"decision": null' in line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("event") == "prediction" and event.get("decision") is not None:
                    ends[event.get("execution")] = event.get("end")
    except (OSError, UnicodeDecodeError):
        return {}
    return ends


def names(record):
    """Stimuli a target or an answer can refer to, in the order they were shown."""
    if not record.plan.get("paradigm"):
        return ()
    info = record.snapshot.get("signal") or {}
    return read_stimuli(record.plan["paradigm"].get("config") or {}, info.get("frequencies") or ())


def answer_text(record, value):
    """A decision named like the targets of the same recording."""
    if value is None:
        return UNDECIDED
    if type(value) in (int, float):
        shown = names(record)
        index = by_frequency(shown, value) if entries(record.plan) else None
        return target_text({"target_hz": value, "target": shown[index].name if index is not None else None})
    if isinstance(value, str):
        match = next((s for s in names(record) if s.name == value), None)
        return target_text({"target": value, "target_hz": match.hz if match else None})
    return str(value)


def trials(record, registry, rows=None, ends=None):
    """Valid trials of one recording. rows and ends replace the saved results after decoding again."""
    scored = rows is not None or classifies(record, registry)  # only algorithms that name a target run again
    rows = valid_rows(record) if rows is None else rows
    ends = decision_ends(record) if ends is None else ends
    rate = (record.snapshot.get("signal") or {}).get("rate")
    # A replayed recording can name its targets in a task without a list. Answers use the same names.
    asked = {round(row["target_hz"], 6): target_text(row) for row in rows if row.get("target_hz") is not None}
    result = []
    for row in rows:
        verdict = outcome(row) if scored else None
        seconds = None
        if verdict and rate:
            end = ends.get(row.get("execution")) if row.get("decision") is not None else row["end"] - row["start"]
            seconds = (end - row.get("onset", 0)) / rate if type(end) is int else None
        value = row.get("decision")
        answer = asked.get(round(value, 6)) if type(value) in (int, float) else None
        if verdict == "correct":
            answer = target_text(row)
        result.append(Trial(record, row, target_text(row), answer or answer_text(record, value), verdict, seconds))
    return result


def candidates(record):
    return len(names(record)) or len((record.snapshot.get("signal") or {}).get("frequencies") or ())


def itr(count, accuracy, seconds):
    """Wolpaw information transfer rate in bits per minute. Zero at or below chance."""
    if count < 2 or not seconds or accuracy <= 1 / count:
        return 0.
    bits = log2(count)
    if accuracy < 1:
        bits += accuracy * log2(accuracy) + (1 - accuracy) * log2((1 - accuracy) / (count - 1))
    return bits * 60 / seconds


def summarize(items):
    """Trials without a decision count as not recognised, so stopping early never looks like a better result."""
    scored = [t for t in items if t.outcome]
    count = Counter(t.outcome for t in scored)
    accuracy = count["correct"] / len(scored) if scored else None
    times = [t.seconds for t in scored if t.seconds is not None]
    seconds = sum(times) / len(times) if times and len(times) == len(scored) else None
    choices = {candidates(t.record) for t in scored}
    rate = itr(choices.pop(), accuracy, seconds) if len(choices) == 1 and seconds else None
    return Summary(len(items), count["correct"], count["wrong"], count["none"], accuracy, seconds, rate)


def by_subject(items):
    groups = {}
    for trial in items:
        groups.setdefault(trial.record.subject, []).append(trial)
    return dict(sorted(groups.items()))


def confusion(items):
    """Targets in rows, answers in columns. The last column counts trials without a decision."""
    scored = [t for t in items if t.outcome]
    used = {t.target for t in scored} | {t.answer for t in scored if t.outcome != "none"}
    order = []
    for record in {id(t.record): t.record for t in scored}.values():
        custom = bool(entries(record.plan))
        for s in names(record):
            text = target_text({"target": s.name if custom else None, "target_hz": s.hz})
            if text in used and text not in order:
                order.append(text)
    order += sorted(used - set(order))
    columns = [*order, UNDECIDED]
    counts = np.zeros((len(order), len(columns)), dtype=int)
    for t in scored:
        counts[order.index(t.target), columns.index(UNDECIDED if t.outcome == "none" else t.answer)] += 1
    if not counts[:, -1].any():
        columns, counts = columns[:-1], counts[:, :-1]
    return order, columns, counts


# Spectrum

@dataclass(frozen=True)
class Spectrum:
    frequencies: np.ndarray
    power: np.ndarray  # [frequency, channel], mean over trials
    channels: tuple
    unit: str
    trials: int
    seconds: float
    shortened: bool  # only the first part of long trials was used
    lines: tuple  # (frequency, signal-to-noise ratio in dB per channel, and of the channel mean)

    def amplitude(self, channel=None):
        power = self.power.mean(axis=1) if channel is None else self.power[:, channel]
        return np.sqrt(power)


def spectrum(items, hz=None, average=False, harmonics=3):
    """Mean spectrum from stimulus onset. No segment ever spans two trials.

    average: average the trials of each recording before the transform. This keeps what is locked to the
    stimulus, such as an SSVEP, and suppresses the rest. Use it only for trials of one flickering target.
    """
    if not items:
        raise ValueError("没有可以分析的试次")
    first = signal_info(items[0].record)
    lengths = [t.row["end"] - t.row["start"] - t.row.get("onset", 0) for t in items]
    length = min(*lengths, LONGEST, SEGMENT_LIMIT // len(first.channels))
    if length < first.rate:
        raise ValueError("最短的试次不足 1 秒，无法计算频谱")
    taper = np.hanning(length + 1)[:-1, None]
    scale = 2 / taper.sum()
    size = 2 ** int(np.ceil(np.log2(max(length, 8 * first.rate))))
    wanted = [hz * k for k in range(1, harmonics + 1) if hz and hz * k < .475 * first.rate]
    step = first.rate / length
    probes = np.array([[f, *(f + side * k * step for side in (-1, 1) for k in NEIGHBOURS)] for f in wanted])
    waves = np.exp(-2j * np.pi * probes.reshape(-1, 1) * np.arange(length) / first.rate) if wanted else None
    total = exact = count = 0
    for record in {id(t.record): t.record for t in items}.values():
        info = signal_info(record)
        if (info.rate, info.channels) != (first.rate, first.channels):
            raise ValueError("所选记录的采样率或通道不同，请分开分析")
        segments = []
        with h5py.File(record.h5, "r") as file:
            for t in items:
                if t.record is record:
                    start = t.row["start"] + t.row.get("onset", 0)
                    data = file["raw_eeg"][start:start + length].astype(float)
                    if len(data) != length or not np.isfinite(data).all():
                        raise ValueError(f"被试 {record.subject} 的第 {t.row['execution']} 次执行信号不完整")
                    segments.append((data - data.mean(axis=0)) * taper)
        if average:
            segments = [np.mean(segments, axis=0)]
        for data in segments:
            total = total + np.abs(np.fft.rfft(data, size, axis=0) * scale) ** 2
            if wanted:
                exact = exact + np.abs(waves @ data * scale) ** 2
            count += 1
    lines = []
    if wanted:
        # Compare each line with the frequencies around it, at the recording's own resolution.
        exact = exact.reshape(*probes.shape, -1)
        usable = (probes > step) & (probes < first.rate / 2)
        for f, power, keep in zip(wanted, exact, usable):
            table = np.column_stack([power, power.mean(axis=1)])
            around = table[1:][keep[1:]].mean(axis=0)
            with np.errstate(divide="ignore", invalid="ignore"):
                ratio = 10 * np.log10(table[0] / around)
            lines.append((f, tuple(float(x) if np.isfinite(x) else None for x in ratio)))
    return Spectrum(np.fft.rfftfreq(size, 1 / first.rate), total / count, first.channels, first.unit,
                    len(items), length / first.rate, length < min(lengths), tuple(lines))


# Decoding again

def decode(record, entry, window_s, step_s, registry, progress=lambda: None):
    """Run an algorithm over the saved trials exactly as the session does. Returns new rows and decision ends."""
    info = signal_info(record)
    width, step = round(window_s * info.rate), round(step_s * info.rate)
    if width < 20 or step < 1:
        raise ValueError("请检查窗口长度和步长")
    entry = dict(entry, config={**entry.get("config", {}), "window_s": window_s})
    rows, ends = [], {}
    with ExitStack() as resources, h5py.File(record.h5, "r") as file:
        current = resources.enter_context(ExitStack())

        def create():
            current.close()  # one instance at a time, a model can be large
            module = registry.create("algorithms", entry, info)
            if callable(getattr(module, "close", None)):
                current.callback(module.close)
            return module

        paradigm = record.plan.get("paradigm")
        if paradigm:
            paradigm = registry.create("paradigms", paradigm, info)
            if callable(getattr(paradigm, "close", None)):
                resources.callback(paradigm.close)
        algorithm = None
        for saved in valid_rows(record):
            if algorithm is not None and callable(getattr(algorithm, "reset_trial", None)):
                algorithm.reset_trial()
            else:
                algorithm = None  # release the last one first
                algorithm = create()
            total, end = saved["end"] - saved["start"], saved.get("onset", 0) + width
            if end > total:
                raise ValueError(f"窗长 {window_s:g} s 超过了试次长度")
            decision, windows = None, 0
            while end <= total:
                stop = saved["start"] + end
                result = algorithm.predict(file["raw_eeg"][stop - width:stop])
                windows += 1
                if result.decision is not None:
                    decision = result.decision
                    ends[saved["execution"]] = end
                    if paradigm and paradigm.after_decision(decision) != "running":
                        break
                end += step
            rows.append(dict(saved, decision=decision, windows=windows))
            progress()
    return rows, ends


# Export

def number(value, digits=4):
    return "" if value is None else round(value, digits)


def trial_table(items):
    head = ["任务", "被试", "记录时间", "记录编号", "执行", "试次", "组", "目标", "目标频率_Hz", "判定", "结果",
            "判定用时_s", "疲劳评分", "开始样本", "结束样本", "刺激开始样本"]
    rows = []
    for t in items:
        row = t.row
        rows.append([t.record.name, t.record.subject, t.record.date, t.record.directory.name, row.get("execution"),
                     row.get("trial"), row.get("block"), row.get("target") or "", number(row.get("target_hz")),
                     t.answer if t.outcome else "", RESULTS.get(t.outcome, ""), number(t.seconds),
                     "" if row.get("fatigue") is None else row["fatigue"], row["start"], row["end"],
                     row["start"] + row.get("onset", 0)])
    return head, rows


def subject_table(items):
    head = ["被试", "试次", "正确", "错误", "未判定", "正确率", "平均判定用时_s", "ITR_bits_per_min"]
    groups = [*by_subject(items).items(), ("合计", items)]
    return head, [[name, s.trials, s.correct, s.wrong, s.undecided, number(s.accuracy), number(s.seconds), number(s.itr)]
                  for name, s in ((name, summarize(group)) for name, group in groups)]


def write_csv(path, head, rows):
    # The byte order mark lets Excel recognise the Chinese headers.
    with open(path, "w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(head)
        writer.writerows(rows)
