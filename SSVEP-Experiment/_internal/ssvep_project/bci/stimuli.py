"""What a participant can be shown: SSVEP targets or imagery classes. Plain plan data, no Qt."""
from dataclasses import dataclass, field
from math import isclose, isfinite
from pathlib import Path

# Drawn by bci.drawing. A plan names one as "@icon/left_hand".
ICONS = {
    "arrow_left": "左箭头", "arrow_right": "右箭头", "arrow_up": "上箭头", "arrow_down": "下箭头",
    "left_hand": "左手", "right_hand": "右手", "feet": "双脚", "tongue": "舌头", "rest": "静息",
    "home": "回原位", "grip": "夹取",
}
ICON = "@icon/"
FIELDS = {"image": "图标", "hz": "频率 / Hz", "phase_deg": "相位 / °", "motion": "动画",
          "sound": "提示音", "code": "标记码"}
LIMIT = 100
MAX_HZ = 100


@dataclass(frozen=True)
class Stimulus:
    """options keeps the plan's own entry, so a module can read extra fields it defines."""
    name: str
    hz: float | None = None
    phase_deg: float | None = None
    image: str = ""
    motion: bool = False
    sound: float | str = ""
    code: int | None = None
    options: dict = field(default_factory=dict, compare=False)


def number(value, low, high):
    return type(value) in (int, float) and isfinite(value) and low <= value <= high


def validate_stimuli(items):
    if not isinstance(items, list) or not 1 <= len(items) <= LIMIT:
        raise ValueError(f"刺激列表应包含 1～{LIMIT} 项")
    names, rates, codes = set(), [], set()
    for i, item in enumerate(items, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 个刺激应为对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 40:
            raise ValueError(f"请填写第 {i} 个刺激的名称，不超过 40 个字")
        if name in names:
            raise ValueError(f"名称“{name}”重复")
        names.add(name)
        if "hz" in item:
            if not number(item["hz"], .1, MAX_HZ):
                raise ValueError(f"“{name}”的频率应为 0.1～{MAX_HZ} Hz")
            if any(isclose(item["hz"], other, abs_tol=1e-6) for other in rates):
                raise ValueError(f"频率 {item['hz']:g} Hz 重复")
            rates.append(item["hz"])
        if "phase_deg" in item and not number(item["phase_deg"], -360, 360):
            raise ValueError(f"“{name}”的相位应在 -360°～360° 之间")
        image = item.get("image", "")
        if not isinstance(image, str) or (image.startswith(ICON) and image[len(ICON):] not in ICONS):
            raise ValueError(f"“{name}”的图标无效：{image}")
        if not isinstance(item.get("motion", False), bool):
            raise ValueError(f"“{name}”的 motion 应为 true 或 false")
        sound = item.get("sound", "")
        if not isinstance(sound, str) and not number(sound, 100, 4000):
            raise ValueError(f"“{name}”的提示音应为 100～4000 Hz 的数值或 WAV 文件")
        code = item.get("code")
        if code is not None:
            if type(code) is not int or code < 0 or code in codes:
                raise ValueError(f"“{name}”的标记码应为非负整数，且不能重复")
            codes.add(code)
    if rates and len(rates) != len(items):
        raise ValueError("请为每个刺激填写频率 hz")


def validate_declaration(spec):
    """The optional "stimuli" block of a paradigm's module.json tells the editor what to show."""
    if spec is None:
        return
    if (not isinstance(spec, dict) or not isinstance(spec.get("label"), str) or not spec["label"].strip()
            or not isinstance(spec.get("fields"), list) or set(spec["fields"]) - FIELDS.keys()):
        raise ValueError("stimuli 需要 label、fields 和 default，fields 可选 " + "、".join(FIELDS))
    validate_stimuli(spec.get("default"))


def entries(plan):
    """The plan's own list, or an empty one when the paradigm shows what the signal file contains."""
    return ((plan["paradigm"] or {}).get("config") or {}).get("stimuli") or []


def read_stimuli(config, frequencies=()):
    items = config.get("stimuli")
    if not items:
        return tuple(Stimulus(f"{i:02d}", hz) for i, hz in enumerate(frequencies, 1))
    keys = ("name", "hz", "phase_deg", "image", "motion", "sound", "code")
    return tuple(Stimulus(**{key: item[key] for key in keys if key in item}, options=item) for item in items)


def by_frequency(stimuli, hz):
    return next((i for i, s in enumerate(stimuli)
                 if s.hz is not None and hz is not None and isclose(s.hz, hz, abs_tol=1e-6)), None)


def find_target(stimuli, item, annotations, custom):
    """Index of the stimulus one trial asks for. The trial names it, or the recording's own label does."""
    for name in (item.get("stimulus"), annotations.get("target")):
        index = next((i for i, s in enumerate(stimuli) if s.name == name), None) if name is not None else None
        if index is not None:
            return index
        if name is not None and name == item.get("stimulus"):
            raise ValueError(f"刺激列表中没有“{name}”")
    hz = annotations.get("target_hz")
    index = by_frequency(stimuli, hz)
    if index is None and custom:
        if any(s.hz is None for s in stimuli):
            raise ValueError("信号没有标明类别。请改用模拟信号，或在任务文件的这一项加上 stimulus")
        if hz is not None:
            raise ValueError(f"信号的目标是 {hz:g} Hz，不在刺激列表中")
    return index


def file_fields(config):
    """Pictures and sounds a plan refers to, as (number, entry, key)."""
    for i, item in enumerate(config.get("stimuli") or [], 1):
        for key in ("image", "sound"):
            value = item.get(key)
            if isinstance(value, str) and value and not value.startswith(ICON):
                yield i, item, key


def resolve_files(config, folder):
    """Paths in a plan file are relative to that file."""
    for _, item, key in file_fields(config):
        item[key] = str((folder / item[key].removeprefix("@plan/")).resolve())


def relative_files(config, folder):
    """Keep files beside the plan portable. Files elsewhere stay absolute."""
    for _, item, key in file_fields(config):
        file = Path(item[key])
        if file.is_absolute() and file.is_relative_to(folder):
            item[key] = file.relative_to(folder).as_posix()


def target_text(row):
    """One trial's requested target, for tables."""
    hz = row.get("target_hz")
    parts = [row["target"]] if row.get("target") else []
    if hz is not None:
        parts.append(f"{hz:g}\u00a0Hz")
    return "  ".join(parts) or "—"


def is_correct(row):
    """Compare a decision with the requested target. None when they cannot be compared."""
    decision, hz, name = row.get("decision"), row.get("target_hz"), row.get("target")
    if hz is not None and type(decision) in (int, float):
        return abs(decision - hz) < 1e-6
    if name and isinstance(decision, str):
        return decision == name
    return None


def outcome(row):
    """'correct', 'wrong', or 'none' for a target the algorithm never answered. None without a target."""
    right = is_correct(row)
    if right is not None:
        return "correct" if right else "wrong"
    asked = row.get("target_hz") is not None or row.get("target")
    return "none" if asked and row.get("decision") is None else None
