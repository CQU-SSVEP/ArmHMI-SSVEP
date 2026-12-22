"""Copy declared resources, never import module code from a plan directory."""
from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from . import __version__
from .markers import marker_table
from .modules import Registry, module_file
from .parameters import parameters
from .stimuli import FIELDS, file_fields
from .plans import SAMPLES, filter_feedback, selections, sources, validate, write_json


@dataclass
class FileRef:
    label: str
    path: Path
    folder: str
    owner: dict
    key: str
    nested: bool = False

    def set(self, value):
        if self.folder == "signals":
            self.owner["file"] = value
        elif self.nested:
            self.owner[self.key] = value
        else:
            self.owner.setdefault("config", {})[self.key] = value


def files(plan, registry):
    """One binding per use, including defaults and repeated source trials."""
    for i, item in enumerate(sources(plan), 1):
        if "file" in item:
            yield FileRef(f"第 {i} 项信号", Path(item["file"]), "signals", item, "file")
    for kind, entry in selections(plan):
        name = entry["id"]
        spec = registry.entries.get((kind, name))
        if spec is None:
            raise ValueError(f"未找到模块 {kind}/{name}，请检查目标电脑的平台版本")
        for key, field in spec.get("parameters", {}).items():
            if field["type"] == "file":
                value = entry.get("config", {}).get(key, field["default"])
                if not isinstance(value, str):
                    raise ValueError(f"{name}.{key} 应为文件路径")
                path = module_file(kind, name, value)
                folder = "models" if kind == "algorithms" else "assets"
                yield FileRef(f"{kind}/{name}.{key}", path, folder, entry, key)
        for i, item, key in file_fields(entry.get("config", {})):
            yield FileRef(f"第 {i} 个刺激的{FIELDS[key]}", Path(item[key]), "assets", item, key, nested=True)


def effective_plan(plan, registry):
    """Freeze the defaults that were in effect on the exporting machine."""
    result = deepcopy(plan)
    result.pop("saved_with", None)
    result["markers"] = marker_table(plan, registry)
    for kind, entry in selections(result):
        config = entry.setdefault("config", {})
        config.update(parameters(registry.entries[kind, entry["id"]], config))
    return result


def provenance(plan, registry):
    """Identify settings and declared resources independently of absolute paths."""
    normalized = effective_plan(plan, registry)
    versions = {f"{kind}/{e['id']}": registry.entries[kind, e["id"]]["version"]
                for kind, e in selections(normalized)}
    resources = {}
    digests = {}
    for ref in files(normalized, registry):
        if not ref.path.is_file():
            raise ValueError(f"{ref.label} 找不到文件：{ref.path}")
        ref.set(ref.path.name)
        if ref.folder == "signals":
            continue  # Do not scan large raw recordings at startup.
        if ref.path not in digests:
            with ref.path.open("rb") as stream:
                digests[ref.path] = hashlib.file_digest(stream, "sha256").hexdigest()
        resources[ref.label] = dict(name=ref.path.name, sha256=digests[ref.path])
    data = json.dumps([normalized, resources], sort_keys=True, ensure_ascii=False, allow_nan=False)
    return dict(revision=hashlib.sha256(data.encode("utf-8")).hexdigest(),
                platform=__version__, modules=versions, files=resources)


def differences(saved, actual):
    if not saved:
        return []
    notes = []
    if saved.get("platform") != actual["platform"]:
        notes.append(f"平台版本 {saved.get('platform')} → {actual['platform']}")
    for key, version in actual["modules"].items():
        previous = saved.get("modules", {}).get(key)
        if previous and previous != version:
            notes.append(f"{key} 版本 {previous} → {version}")
    for key, item in actual["files"].items():
        if key in saved.get("files", {}) and item != saved["files"][key]:
            notes.append(f"{key} 文件名或内容已变化")
    if "recording_revision" not in saved and saved.get("revision") != actual["revision"]:
        notes.append("当前任务或资源与导出时不同")
    return notes


def export_plan(plan, destination, registry=None, *, include_signals=False):
    """Publish a new directory only after every selected file has copied."""
    registry = registry or Registry()
    validate(plan, registry)
    result = effective_plan(plan, registry)
    filter_feedback(result, registry)
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError("目录已存在，请换一个新名称")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as staging:
        folder = Path(staging) / "plan"
        folder.mkdir()
        bindings = []
        copied = {}
        used = set()
        for ref in files(result, registry):
            path = ref.path
            if not path.is_file():
                raise ValueError(f"{ref.label} 找不到文件：{path}")
            if ref.folder == "signals" and path.parent == SAMPLES:
                bindings.append((ref, "@samples/" + path.name))
                continue
            key = (ref.folder, path)
            if key not in copied:
                relative = Path(ref.folder) / path.name
                index = 1
                while relative.as_posix().casefold() in used:
                    index += 1
                    relative = Path(ref.folder) / str(index) / path.name
                used.add(relative.as_posix().casefold())
                copied[key] = relative
                if ref.folder != "signals" or include_signals:
                    (folder / relative).parent.mkdir(parents=True, exist_ok=True)
                    copyfile(path, folder / relative)
            prefix = "" if ref.folder == "signals" else "@plan/"
            bindings.append((ref, prefix + copied[key].as_posix()))
            if ref.folder != "signals":
                ref.set(str(folder / copied[key]))
        result["saved_with"] = provenance(result, registry)
        for ref, value in bindings:
            ref.set(value)
        write_json(result, folder / "experiment.json")
        folder.rename(destination)
    return destination / "experiment.json"
