"""Read saved sessions without creating modules, replaying feedback or changing files."""
from array import array
from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path

import h5py
import numpy as np

from ..plans import selections, set_sources

STATUS = {"complete": "已完成", "failed": "失败", "stopped": "提前结束",
          "interrupted": "中断", "replaced": "重做前", "skipped": "跳过",
          "incomplete": "记录不全"}
MARKS = {"marker", "source_marker", "annotation"}
FILTER_LIMIT = 8_000_000  # values filtered for one view


def read_object(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(path.name)
    return data


class Recording:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.h5 = self.directory / "session.h5"
        self.issues = []
        self.snapshot = self._read("snapshot.json")
        self.summary = self._read("summary.json")
        self.attempts = self.summary.get("attempts") or []
        if not isinstance(self.attempts, list) or not all(
                isinstance(x, dict) and all(type(x.get(k)) is int for k in ("execution", "start", "end"))
                for x in self.attempts):
            self.issues.append("执行列表损坏")
            self.attempts = []
        if not self.h5.is_file() or not (self.directory / "events.jsonl").is_file():
            self.issues.append("缺少信号或事件文件")
        plan = self.snapshot.get("plan")
        self.plan = plan if isinstance(plan, dict) else {}
        self.name = self.plan.get("name") or self.directory.name
        self.subject = self.snapshot.get("subject") or "—"
        algorithm = self.plan.get("algorithm")
        self.algorithm = algorithm.get("id") if isinstance(algorithm, dict) else "—"
        self.status = "incomplete" if self.issues else str(self.summary.get("status", "incomplete"))
        if type(self.snapshot.get("width", 0)) is not int:
            self.plan = {}
            self.issues.append("快照窗长无效")
            self.status = "incomplete"
        self.date = self.snapshot.get("started_at")
        if not self.date:
            try:
                date = datetime.strptime(self.directory.name[:15], "%Y%m%d-%H%M%S")
                self.date = date.isoformat(timespec="seconds")
            except ValueError:
                self.date = ""
        self.date = str(self.date).replace("T", " ")[:19]
        self.search = " ".join(map(str, (self.name, self.subject, self.date, self.directory.name, self.algorithm,
                                         self.snapshot.get("modules"), self.snapshot.get("version"),
                                         self.snapshot.get("provenance")))).casefold()

    def _read(self, filename):
        try:
            return read_object(self.directory / filename)
        except (OSError, ValueError):
            self.issues.append(f"{filename} 缺失或无法读取")
            return {}

    def matches(self, query, status=None):
        return (not status or self.status == status) and all(x in self.search for x in query.casefold().split())

    def inspect_signal(self):
        """Only expose slices whose execution boundaries agree with the raw file."""
        with h5py.File(self.h5, "r") as file:
            data = file["raw_eeg"]
            if data.ndim != 2 or not data.shape[1] or data.shape[0] != self.summary.get("samples"):
                raise ValueError("信号长度与摘要不一致")
            attrs = file["metadata"].attrs
            self.rate = float(attrs["srate"])
            if not np.isfinite(self.rate) or self.rate <= 0:
                raise ValueError("采样率无效")
            self.unit = str(attrs.get("unit", ""))
            names = str(attrs.get("channel_names", "")).split(",")
            self.channels = [names[i] if i < len(names) and names[i] else f"CH {i+1}" for i in range(data.shape[1])]
            saved = file.get("attempts")
            if (len(saved) if saved is not None else 1) != len(self.attempts):
                raise ValueError("执行次数与信号文件不一致")
            for i, row in enumerate(self.attempts):
                left, right = row["start"], row["end"]
                if (row["execution"] != i + 1 or type(row.get("onset", 0)) is not int
                        or not 0 <= left <= right <= len(data)
                        or left != (self.attempts[i - 1]["end"] if i else 0)):
                    raise ValueError("执行区间不连续")
                segment = json.loads(saved[i]) if saved is not None else dict(start=0, end=len(data))
                keys = ("start", "end", "execution", "onset") if saved is not None else ("start", "end")
                if any(segment.get(k) != row.get(k) for k in keys):
                    raise ValueError("执行区间与信号文件不一致")

    def focus(self, row, event=None):
        """The raw samples of an execution that an event refers to, and a cursor. Windows use local offsets."""
        left, right = row["start"], row["end"]
        cursor = None
        if event and "start" in event and "end" in event:
            left, right = left + event["start"], left + event["end"]
            if not row["start"] <= left < right <= row["end"]:
                raise ValueError("输入窗口超出本次执行")
        elif event and "sample" in event:
            cursor = event["sample"]
            if not left <= cursor <= right:
                raise ValueError("事件超出本次执行")
            radius = max(1, round(self.rate))
            left, right = max(left, cursor - radius), min(right, cursor + radius)
        return left, right, cursor

    def segment(self, row, left, right, channels, limit=2400, display=None):
        """Samples for the screen: their positions and [samples, channels]. Never reads outside the execution.

        display is a DisplayFilter. It changes only what is returned, the file is opened read only.
        """
        if not row["start"] <= left < right <= row["end"]:
            raise ValueError("显示范围超出本次执行")
        stride = max(1, (right - left + limit - 1) // limit)
        with h5py.File(self.h5, "r") as file:
            data = file["raw_eeg"]
            if not display:
                values = data[left:right:stride][:, channels]
            else:
                if (right - left) * data.shape[1] > FILTER_LIMIT:
                    raise ValueError("这段信号太长，请先放大再滤波")
                margin = display.margin(self.rate)
                start = max(row["start"], left - margin)
                values = data[start:min(row["end"], right + margin)][:, channels]
                values = display.zero_phase(values, self.rate)[left - start:right - start:stride]
        return np.arange(left, right, stride), values

    def replay_issue(self, row, *, signal_only=False):
        if not row:
            return "没有可回放的执行"
        available = row["end"] - row["start"] - row.get("onset", 0)
        if available <= 0:
            return "此执行没有可回放的信号"
        if not signal_only:
            if not self.plan:
                return "缺少任务快照，可仅载入信号"
            if self.plan.get("algorithm") and available < self.snapshot.get("width", 0):
                return "信号不足一个预测窗口，仍可查看或仅载入信号"
        return ""

    def replay_plan(self, row, *, signal_only=False):
        """Create an unsaved single-execution draft. No imports, playback or file copies."""
        self.inspect_signal()
        if row not in self.attempts:
            raise ValueError("未找到该次执行")
        issue = self.replay_issue(row, signal_only=signal_only)
        if issue:
            raise ValueError(issue)
        plan = deepcopy(self.plan)
        plan.pop("saved_with", None)
        if signal_only:
            plan = dict(window_s=1.0, step_s=.25, algorithm=None, paradigm=None, feedback=[])
        else:
            if self.snapshot.get("provenance"):
                # The source and plan revision change. Still check module and resource versions.
                saved = deepcopy(self.snapshot["provenance"])
                saved["recording_revision"] = saved.pop("revision", None)
                plan["saved_with"] = saved
            for kind, entry in selections(plan):
                key = f"{kind}/{entry['id']}"
                defaults = self.snapshot.get("parameters", {}).get(key, {})
                entry.setdefault("config", {}).update(defaults)
            plan["markers"] = self.snapshot.get("markers", {})
        plan["name"] = f"{self.name} · 回放 #{row['execution']}"
        plan.pop("schedule", None)  # One execution replays once, whatever the original blocks were.
        set_sources(plan, [dict(file=str(self.h5), trial=row["execution"])])
        return plan


def recordings(root):
    """Scan just one output level. Never search a drive recursively."""
    def is_run(path):
        return (path / "snapshot.json").is_file() or (path / "summary.json").is_file()

    if not root.exists():
        return []
    paths = [root] if is_run(root) else (d for d in root.iterdir() if d.is_dir() and is_run(d))
    return sorted(map(Recording, paths), key=lambda r: (r.date, r.directory.name), reverse=True)


class EventLog:
    """Keep byte offsets, not decoded results, for long recordings."""
    def __init__(self, directory):
        self.path = directory / "events.jsonl"
        self.offsets = defaultdict(lambda: array("Q"))
        self.bad_lines = 0
        with self.path.open("rb") as stream:
            end = 0
            for line in stream:
                pos = end
                end += len(line)
                try:
                    event = json.loads(line)
                    number, kind = event.get("execution"), event["event"]
                    if number is None and kind == "end":
                        continue
                    if not isinstance(number, int) or not isinstance(kind, str):
                        raise ValueError
                    if not isinstance(event.get("elapsed_s", 0), (int, float)):
                        raise ValueError
                    for key in ("sample", "start", "end", "window_end"):
                        if key in event and not isinstance(event[key], int):
                            raise ValueError
                    if not isinstance(event.get("payload", {}), dict):
                        raise ValueError
                    if number > 0:
                        self.offsets[number, "all"].append(pos)
                        if kind in MARKS:
                            self.offsets[number, "markers"].append(pos)
                        elif kind in ("prediction", "feedback"):
                            self.offsets[number, kind].append(pos)
                except (ValueError, TypeError, KeyError, AttributeError):
                    self.bad_lines += 1

    def read(self, offsets):
        with self.path.open("rb") as stream:
            for pos in offsets:
                stream.seek(pos)
                yield json.loads(stream.readline())
