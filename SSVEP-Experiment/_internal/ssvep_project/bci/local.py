"""This computer's settings. They stay beside the records in local.json, never in a plan."""
from copy import deepcopy
import json

from .plans import write_json

DEFAULTS = {
    "display": {"mode": "window", "screen": ""},
    "arm": {"output": "off"},
    "recorder": {"host": "127.0.0.1", "port": 8712, "channels": 8, "rate": 250},
    "recent_plans": [],
}
DISPLAY_MODES = ("window", "fullscreen", "off")
ARM_OUTPUTS = ("off", "simulation")
RECENT_LIMIT = 10


def _whole(value, low, high):
    return type(value) is int and low <= value <= high


CHECKS = {
    ("display", "mode"): lambda v: v in DISPLAY_MODES,
    ("display", "screen"): lambda v: isinstance(v, str),
    ("arm", "output"): lambda v: v in ARM_OUTPUTS,
    ("recorder", "host"): lambda v: isinstance(v, str) and bool(v.strip()),
    ("recorder", "port"): lambda v: _whole(v, 1, 65535),
    ("recorder", "channels"): lambda v: _whole(v, 1, 256),
    ("recorder", "rate"): lambda v: _whole(v, 1, 10000),
}


def read_local(root):
    """Missing or unreadable values fall back to the defaults, one value at a time."""
    settings = deepcopy(DEFAULTS)
    try:
        saved = json.loads((root / "local.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return settings
    if not isinstance(saved, dict):
        return settings
    for (group, key), valid in CHECKS.items():
        value = saved.get(group, {}).get(key) if isinstance(saved.get(group), dict) else None
        if value is not None and valid(value):
            settings[group][key] = value
    recent = saved.get("recent_plans")
    if isinstance(recent, list):
        settings["recent_plans"] = [item for item in recent if isinstance(item, str)][:RECENT_LIMIT]
    return settings


def save_local(root, settings):
    for (group, key), valid in CHECKS.items():
        if not valid(settings[group][key]):
            raise ValueError(f"本机设置 {group}.{key} 无效")
    write_json(settings, root / "local.json")


def remember_plan(settings, path):
    """Most recent first. Built-in and library plans are listed anyway, so callers pass other files."""
    recent = [item for item in settings["recent_plans"] if item != str(path)]
    settings["recent_plans"] = [str(path), *recent][:RECENT_LIMIT]
