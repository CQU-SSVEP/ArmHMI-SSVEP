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
from .devices.sources import open_source, source_kind, validate_source
from .modules import ROOT, Registry
from .parameters import parameters
from .markers import validate_markers
from .stimuli import by_frequency, entries, find_target, read_stimuli, relative_files, resolve_files, validate_stimuli

DEFAULT_PLAN = ROOT / "examples/ssvep/experiment.json"
DEMO_PLAN = DEFAULT_PLAN.with_name("three_targets.json")
PRESENTATION_PLAN = DEFAULT_PLAN.with_name("presentation.json")
DIRECTIONS_PLAN = DEFAULT_PLAN.with_name("directions.json")
IMAGERY_PLAN = ROOT / "paradigms/motor_imagery/example.json"
SIMULATED_PLAN = ROOT / "algorithms/channel_rms/example.json"
BUILTIN_PLANS = (DEFAULT_PLAN, DEMO_PLAN, DIRECTIONS_PLAN, PRESENTATION_PLAN, IMAGERY_PLAN, SIMULATED_PLAN)
SAMPLES = ROOT.parent / "data/ssvep/Nakanishi2015_S01_by_target"
# Runs a task without a recording: the screen, the timing and the record are real, the signal is not.
TEST_SIGNAL = {"kind": "simulated", "rate": 250, "channels": 8, "duration_s": 4, "seed": 1, "trial": 1}
SCHEDULE = {"blocks": 1, "shuffle": False, "block_rest_s": 0}


def sources(plan):
    if "trials" in plan:
        return plan["trials"]
    return [plan["source"]]


def generated(plan):
    """A single simulated signal and a stimulus list describe the task. The trials follow from the list."""
    return ("source" in plan and source_kind(plan["source"]) == "simulated"
            and "stimulus" not in plan["source"] and bool(entries(plan)))


def trial_items(plan, registry):
    """The trials of one block: the plan's own list, or every stimulus shown "repeats" times."""
    if not generated(plan):
        return sources(plan)
    paradigm, source = plan["paradigm"], plan["source"]
    config = {**paradigm["config"],
              **parameters(registry.entries.get(("paradigms", paradigm["id"]), {}), paradigm["config"])}
    names = [item["name"] for item in entries(plan)] * config.get("repeats", 1)
    duration = config.get("active_s", source["duration_s"])
    return [{**source, "trial": number, "duration_s": duration, "stimulus": name}
            for number, name in enumerate(names, 1)]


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


def signal_labels(plan):
    """What each listed signal contains, as (candidate frequencies, labels). Unreadable files count as unknown."""
    result = []
    for item in sources(plan):
        try:
            source = open_source(item)
            result.append((source.info.frequencies, source.annotations))
        except (OSError, ValueError, KeyError):
            result.append(((), {}))
    return result


def sample_trials(stimuli):
    """One built-in trial per target, or an empty list unless every frequency was recorded."""
    files = {float(path.stem.split("_")[-1].removesuffix("Hz")): path for path in SAMPLES.glob("target_*Hz.mat")}
    recorded = read_stimuli({}, sorted(files))
    found = [by_frequency(recorded, s.hz) for s in stimuli]
    return [] if None in found else [dict(file=str(files[recorded[i].hz]), trial=1) for i in found]


def fit_signal(plan, registry, labels=None):
    """Keep a signal that can serve the plan's stimulus list, or replace it. Returns a sentence if it changed."""
    if not entries(plan):
        return ""
    stimuli = read_stimuli(plan["paradigm"]["config"])
    items = sources(plan)
    algorithm = plan["algorithm"]
    if all(source_kind(item) == "simulated" for item in items):
        names = {s.name for s in stimuli}
        if any("stimulus" in item and item["stimulus"] not in names for item in items):
            set_sources(plan, [{k: v for k, v in items[0].items() if k != "stimulus"}])
            return "试次列表改为按新的列表自动生成。"
        return ""
    try:
        for item, (frequencies, annotations) in zip(items, labels or signal_labels(plan)):
            find_target(stimuli, item, annotations, True)
            recorded = read_stimuli({}, frequencies)
            if recorded and any(s.hz is not None and by_frequency(recorded, s.hz) is None for s in stimuli):
                raise ValueError
        return ""
    except ValueError:
        pass
    if all(Path(item["file"]).parent == SAMPLES for item in items) and (trials := sample_trials(stimuli)):
        set_sources(plan, trials)
        return f"试次列表换成这 {len(trials)} 个目标的内置数据，每个 1 次，可以试跑解码。"
    set_sources(plan, [dict(TEST_SIGNAL)])
    if algorithm and registry.requires_frequencies("algorithms", algorithm["id"]):
        plan["algorithm"] = None
    plan["feedback"] = [entry for entry in plan["feedback"]
                        if not registry.requires_frequencies("feedback", entry["id"])]
    return "回放数据与这个列表不符，已改用模拟信号：画面、流程和记录照常，但没有真实脑电，不能解码。"


def expand(plan, seed=None, count=None):
    """Planned trials as (block, index into the trial list). Shuffle each block with one seeded generator."""
    count, settings = count or len(sources(plan)), schedule(plan)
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
        raise ValueError("请输入任务名称")
    if ("trials" in plan) == ("source" in plan):
        raise ValueError("任务应提供试次列表或单个样本")
    validate_markers(plan.get("markers", {}))
    saved = plan.get("saved_with", {})
    if not isinstance(saved, dict) or not all(isinstance(saved.get(k, {}), dict) for k in ("modules", "files")):
        raise ValueError("任务版本信息格式有误")
    items = sources(plan)
    if not isinstance(items, list) or not items:
        raise ValueError("请至少添加一个试次")
    if len(items) > 1 and not plan["paradigm"]:
        raise ValueError("多试次任务需要选择范式")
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
            if kind == "paradigms" and entries(plan):
                if registry.requires_frequencies(kind, name) and not all("hz" in item for item in entries(plan)):
                    raise ValueError("请为每个刺激目标填写频率 hz")
            elif simulated and registry.requires_frequencies(kind, name):
                raise ValueError(f"模拟信号没有候选频率，请更换模块 {name}，或用“连续解码”模板新建任务")
    if plan["paradigm"] and plan["paradigm"]["id"] == "ssvep_selection":
        validate_presentation(plan["paradigm"].get("config", {}))
    if plan["paradigm"] and "stimuli" in plan["paradigm"].get("config", {}):
        validate_stimuli(plan["paradigm"]["config"]["stimuli"])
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
            resolve_files(config, path.parent)
            for key, value in config.items():
                if isinstance(value, str) and value.startswith("@plan/"):
                    if f"{kind}/{entry['id']}.{key}" not in declared:
                        registry = registry or Registry()
                        spec = registry.entries.get((kind, entry["id"]), {})
                        if spec.get("parameters", {}).get(key, {}).get("type") != "file":
                            continue
                    file = (path.parent / value[6:]).resolve()
                    if not file.is_relative_to(path.parent):
                        raise ValueError(f"{entry['id']}.{key} 文件不在任务目录中")
                    config[key] = str(file)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"任务文件格式有误：{exc}") from exc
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
        relative_files(entry.get("config", {}), path.parent)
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
