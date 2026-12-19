"""Optional, sample-timed steps shared by cued paradigms. No UI or device code."""
from dataclasses import dataclass
from math import isfinite

NAMES = {"text": "指导语", "fixation": "注视点", "tone": "提示音"}


@dataclass(frozen=True)
class Step:
    kind: str
    text: str
    end: int


def seconds(value, label, minimum=0):
    if type(value) not in (int, float) or not isfinite(value) or not minimum <= value <= 120:
        raise ValueError(f"{label}时长应为 {minimum}～120 秒")
    return value


def introduction(config, rate):
    """Compile per-trial steps to cumulative sample deadlines."""
    items = config.get("before", [])
    if not isinstance(items, list):
        raise ValueError("试次前组件应为列表")
    steps = []
    end = 0
    for item in items:
        kind = item.get("kind") if isinstance(item, dict) else None
        if not isinstance(kind, str) or kind not in NAMES:
            raise ValueError(f"未知的试次前组件 {kind}")
        text = item.get("text", "") if kind == "text" else ""
        if not isinstance(text, str) or (kind == "text" and not text.strip()):
            raise ValueError("请填写指导语")
        duration = seconds(item.get("seconds"), NAMES[kind], .2 if kind == "tone" else .1)
        end += max(1, round(duration * rate))
        steps.append(Step(kind, text.strip(), end))
    return steps


def validate_presentation(config):
    introduction(config, 1000)
    for key, name in (("cue_s", "提示"), ("rest_s", "休息"), ("rating_s", "评分")):
        seconds(config.get(key, 0), name)
    cols = config.get("columns", 4)
    if type(cols) is not int or not 1 <= cols <= 12:
        raise ValueError("目标列数应为 1～12 的整数")
    contrast = config.get("contrast", .6)
    if type(contrast) not in (int, float) or not 0 <= contrast <= 1:
        raise ValueError("刺激对比度应在 0～1 之间")
    step = config.get("phase_step_deg", 0)
    if type(step) not in (int, float) or not -360 <= step <= 360:
        raise ValueError("相邻目标相位差应在 -360°～360° 之间")
    every = config.get("rating_every", 1)
    if type(every) is not int or not 0 <= every <= 9999:
        raise ValueError("评分间隔应为 0～9999 的整数")


class CuedParadigm:
    """Optional shared timing and presentation fields for trial-based modules."""

    def __init__(self, config, rate):
        validate_presentation(config)
        self.before = introduction(config, rate)
        self.cue_s = config.get("cue_s", 0)
        self.rest_s = config.get("rest_s", 0)
        self.rating_s = config.get("rating_s", 0)
        self.rating_every = config.get("rating_every", 1)
        self.columns = config.get("columns", 4)
        self.contrast = config.get("contrast", .6)
        self.phase_step_deg = config.get("phase_step_deg", 0)

    def after_decision(self, decision):
        return "feedback"
