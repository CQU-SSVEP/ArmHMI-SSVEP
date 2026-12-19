"""Plan files contain the repeatable task only. Resolve paths at the file boundary."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .components import validate_presentation
from .devices.sources import source_kind, validate_source
from .modules import ROOT
from .parameters import parameters
from .markers import validate_markers

DEFAULT_PLAN = ROOT / "examples/ssvep/experiment.json"
DEMO_PLAN = DEFAULT_PLAN.with_name("three_targets.json")
PRESENTATION_PLAN = DEFAULT_PLAN.with_name("presentation.json")
SIMULATED_PLAN = ROOT / "algorithms/channel_rms/example.json"
BUILTIN_PLANS = (DEFAULT_PLAN, DEMO_PLAN, PRESENTATION_PLAN, SIMULATED_PLAN)
SAMPLES = ROOT.parent / "data/ssvep/Nakanishi2015_S01_by_target"


def sources(plan):
    if "trials" in plan:
        return plan["trials"]
    return [plan["source"]]


def set_sources(plan, items):
    plan.pop("trials", None)
    plan.pop("source", None)
    if len(items) == 1:
        plan["source"] = items[0]
    else:
        plan["trials"] = items


def uses_confirmation(algorithm):
    """Shared controls for CCA and modules opting in with both parameters."""
    return bool(algorithm) and (algorithm["id"] in ("scca", "fbscca") or
                                {"threshold", "confirmations"} <= algorithm.get("config", {}).keys())


def select_algorithm(plan, key):
    current = plan["algorithm"]
    if key and current and key == current["id"]:
        return deepcopy(current)
    return {"id": key, "config": {}} if key else None


def validate(plan, registry=None):
    if not isinstance(plan, dict) or not isinstance(plan.get("name"), str) or not plan["name"].strip():
        raise ValueError("请输入方案名称")
    if ("trials" in plan) == ("source" in plan):
        raise ValueError("方案应提供试次列表或单个样本")
    validate_markers(plan.get("markers", {}))
    items = sources(plan)
    if not isinstance(items, list) or not items:
        raise ValueError("请至少添加一个试次")
    if len(items) > 1 and not plan["paradigm"]:
        raise ValueError("多试次方案需要选择范式")
    for idx, item in enumerate(items, 1):
        try:
            validate_source(item, SAMPLES)
        except ValueError as exc:
            raise ValueError(f"第 {idx} 项{exc}") from exc
    for key in ("window_s", "step_s"):
        if not math.isfinite(plan[key]) or plan[key] <= 0:
            raise ValueError("窗长与步长必须为正数")
    if not isinstance(plan["feedback"], list):
        raise ValueError("反馈应为列表")
    simulated = any(source_kind(item) == "simulated" for item in items)
    for kind, entries in (("paradigms", [plan["paradigm"]]), ("algorithms", [plan["algorithm"]]),
                          ("feedback", plan["feedback"])):
        seen = set()
        for entry in entries:
            if entry is None and kind != "feedback":
                continue
            if not isinstance(entry, dict) or not isinstance(entry.get("config", {}), dict):
                raise ValueError("模块配置应为对象")
            if not isinstance(entry.get("id"), str) or entry["id"] in seen:
                raise ValueError("模块标识缺失或重复")
            seen.add(entry["id"])
            if registry and (kind, entry["id"]) not in registry.entries:
                raise ValueError(f"未找到模块 {kind}/{entry['id']}")
            if registry:
                parameters(registry.entries[kind, entry["id"]], entry.get("config", {}))
            if simulated and registry and registry.requires_frequencies(kind, entry["id"]):
                raise ValueError(f"模拟信号没有候选频率，请更换模块 {entry['id']} 或选择多通道模拟方案")
    if plan["paradigm"] and plan["paradigm"]["id"] == "ssvep_selection":
        validate_presentation(plan["paradigm"].get("config", {}))
    if uses_confirmation(plan["algorithm"]):
        cfg = plan["algorithm"].get("config", {})
        if not 0 <= cfg.get("threshold", .4) <= 1 or type(cfg.get("confirmations", 3)) is not int or cfg.get("confirmations", 3) < 1:
            raise ValueError("阈值范围为 0～1，确认窗数应为正整数")


def read_plan(path=DEFAULT_PLAN):
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    try:
        for item in sources(data):
            if source_kind(item) != "file":
                continue
            name = item["file"]
            if name.startswith("@samples/"):
                item["file"] = str(SAMPLES / Path(name).name)
            else:
                item["file"] = str((path.parent / name).resolve())
        validate(data)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"方案文件格式有误：{exc}") from exc
    return data


def save_plan(plan, path):
    path = Path(path).resolve()
    validate(plan)
    saved = deepcopy(plan)
    for item in sources(saved):
        if source_kind(item) != "file":
            continue
        file = Path(item["file"])
        if file.parent == SAMPLES:
            item["file"] = "@samples/" + file.name
            continue
        try:
            item["file"] = Path(os.path.relpath(item["file"], path.parent)).as_posix()
        except ValueError:  # Different Windows volumes.
            item["file"] = str(Path(item["file"]).resolve())
    text = json.dumps(saved, ensure_ascii=False, allow_nan=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        f.write(text + "\n")
    try:
        Path(f.name).replace(path)
    finally:
        Path(f.name).unlink(missing_ok=True)
