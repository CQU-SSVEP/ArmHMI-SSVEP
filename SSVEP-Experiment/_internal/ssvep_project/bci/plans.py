"""Plan files contain the repeatable task only. Resolve paths at the file boundary."""
from copy import deepcopy
import json
import math
import os
from pathlib import Path
import random
from tempfile import NamedTemporaryFile
import time

from .components import validate_presentation
from .devices.sources import source_kind, validate_source
from .modules import ROOT, Registry
from .parameters import parameters
from .markers import validate_markers

DEFAULT_PLAN = ROOT / "examples/ssvep/experiment.json"
DEMO_PLAN = DEFAULT_PLAN.with_name("three_targets.json")
PRESENTATION_PLAN = DEFAULT_PLAN.with_name("presentation.json")
SIMULATED_PLAN = ROOT / "algorithms/channel_rms/example.json"
BUILTIN_PLANS = (DEFAULT_PLAN, DEMO_PLAN, PRESENTATION_PLAN, SIMULATED_PLAN)
SAMPLES = ROOT.parent / "data/ssvep/Nakanishi2015_S01_by_target"
SCHEDULE = {"blocks": 1, "shuffle": False, "block_rest_s": 0}


def sources(plan):
    if "trials" in plan:
        return plan["trials"]
    return [plan["source"]]


def schedule(plan):
    """Optional repeats of the trial list. A plan without "schedule" runs the list once, in order."""
    value = plan.get("schedule", {})
    if not isinstance(value, dict) or value.keys() - SCHEDULE.keys():
        raise ValueError("试次安排只能包含 blocks、shuffle 和 block_rest_s")
    result = {**SCHEDULE, **value}
    if type(result["blocks"]) is not int or not 1 <= result["blocks"] <= 999:
        raise ValueError("组数应为 1～999 的整数")
    if not isinstance(result["shuffle"], bool):
        raise ValueError("组内随机顺序应为 true 或 false")
    rest = result["block_rest_s"]
    if type(rest) not in (int, float) or not math.isfinite(rest) or not 0 <= rest <= 3600:
        raise ValueError("组间休息应为 0～3600 秒")
    return result


def set_schedule(plan, **values):
    """Write only what differs from running the list once, so older plans stay unchanged."""
    merged = {**schedule(plan), **values}
    kept = {key: value for key, value in merged.items() if value != SCHEDULE[key]}
    if kept:
        plan["schedule"] = kept
    else:
        plan.pop("schedule", None)


def expand(plan, seed=None):
    """Planned trials as (block, index into the trial list). Shuffle each block with one seeded generator."""
    count, settings = len(sources(plan)), schedule(plan)
    generator = random.Random(seed)
    order = []
    for block in range(1, settings["blocks"] + 1):
        items = list(range(count))
        if settings["shuffle"]:
            generator.shuffle(items)
        order.extend((block, index) for index in items)
    return order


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


def filter_feedback(plan, registry):
    """Apply the same output compatibility rules in headless runs and exports as in the console."""
    name = (plan["algorithm"] or {}).get("id")
    output = registry.entries.get(("algorithms", name), {}).get("output")
    simulated = any(source_kind(item) == "simulated" for item in sources(plan))
    plan["feedback"] = [entry for entry in plan["feedback"]
                        if registry.feedback_enabled(entry["id"], output, simulated)]


def selections(plan):
    for kind, entries in (("paradigms", [plan["paradigm"]]), ("algorithms", [plan["algorithm"]]),
                          ("feedback", plan["feedback"])):
        for entry in entries:
            if entry is not None or kind == "feedback":
                yield kind, entry


def validate(plan, registry=None, *, allow_missing=False):
    if not isinstance(plan, dict) or not isinstance(plan.get("name"), str) or not plan["name"].strip():
        raise ValueError("请输入方案名称")
    if ("trials" in plan) == ("source" in plan):
        raise ValueError("方案应提供试次列表或单个样本")
    validate_markers(plan.get("markers", {}))
    saved = plan.get("saved_with", {})
    if not isinstance(saved, dict) or not all(isinstance(saved.get(k, {}), dict) for k in ("modules", "files")):
        raise ValueError("方案版本信息格式有误")
    items = sources(plan)
    if not isinstance(items, list) or not items:
        raise ValueError("请至少添加一个试次")
    if len(items) > 1 and not plan["paradigm"]:
        raise ValueError("多试次方案需要选择范式")
    if "schedule" in plan and schedule(plan) != SCHEDULE and not plan["paradigm"]:
        raise ValueError("分组或随机顺序需要选择范式")
    for idx, item in enumerate(items, 1):
        try:
            validate_source(item, SAMPLES, allow_missing=allow_missing)
        except ValueError as exc:
            raise ValueError(f"第 {idx} 项{exc}") from exc
    for key in ("window_s", "step_s"):
        if not math.isfinite(plan[key]) or plan[key] <= 0:
            raise ValueError("窗长与步长必须为正数")
    if not isinstance(plan["feedback"], list):
        raise ValueError("反馈应为列表")
    simulated = any(source_kind(item) == "simulated" for item in items)
    seen = set()
    for kind, entry in selections(plan):
        if not isinstance(entry, dict) or not isinstance(entry.get("config", {}), dict):
            raise ValueError("模块配置应为对象")
        name = entry.get("id")
        if not isinstance(name, str) or (kind, name) in seen:
            raise ValueError("模块标识缺失或重复")
        seen.add((kind, name))
        if registry:
            if (kind, name) not in registry.entries:
                raise ValueError(f"未找到模块 {kind}/{name}")
            parameters(registry.entries[kind, name], entry.get("config", {}))
            if simulated and registry.requires_frequencies(kind, name):
                raise ValueError(f"模拟信号没有候选频率，请更换模块 {name} 或选择多通道模拟方案")
    if plan["paradigm"] and plan["paradigm"]["id"] == "ssvep_selection":
        validate_presentation(plan["paradigm"].get("config", {}))
    if uses_confirmation(plan["algorithm"]):
        cfg = plan["algorithm"].get("config", {})
        if not 0 <= cfg.get("threshold", .4) <= 1 or type(cfg.get("confirmations", 3)) is not int or cfg.get("confirmations", 3) < 1:
            raise ValueError("阈值范围为 0～1，确认窗数应为正整数")


def plan_file(path):
    path = Path(path).resolve()
    return path / "experiment.json" if path.is_dir() else path


def read_plan(path=DEFAULT_PLAN, *, allow_missing=False):
    path = plan_file(path)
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
        validate(data, allow_missing=allow_missing)
        declared = data.get("saved_with", {}).get("files", {})
        registry = None
        for kind, entry in selections(data):
            config = entry.get("config", {})
            for key, value in config.items():
                if isinstance(value, str) and value.startswith("@plan/"):
                    if f"{kind}/{entry['id']}.{key}" not in declared:
                        registry = registry or Registry()
                        spec = registry.entries.get((kind, entry["id"]), {})
                        if spec.get("parameters", {}).get(key, {}).get("type") != "file":
                            continue
                    file = (path.parent / value[6:]).resolve()
                    if not file.is_relative_to(path.parent):
                        raise ValueError(f"{entry['id']}.{key} 文件不在方案目录中")
                    config[key] = str(file)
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
    for kind, entry in selections(saved):
        for key, value in entry.get("config", {}).items():
            field = f"{kind}/{entry['id']}.{key}"
            if field in saved.get("saved_with", {}).get("files", {}) and isinstance(value, str):
                file = Path(value)
                if file.is_absolute() and file.is_relative_to(path.parent):
                    entry["config"][key] = "@plan/" + file.relative_to(path.parent).as_posix()
    write_json(saved, path)


def write_json(saved, path):
    text = json.dumps(saved, ensure_ascii=False, allow_nan=False, indent=2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as f:
        f.write(text + "\n")
    try:
        for attempt in range(20):
            try:
                Path(f.name).replace(path)
                break
            except PermissionError:
                # Windows refuses the swap while a scanner or an editor briefly holds the old file.
                if attempt == 19:
                    raise
                time.sleep(.05)
    finally:
        Path(f.name).unlink(missing_ok=True)
