"""Public Python contracts. Module discovery reads JSON only."""
from copy import deepcopy
from dataclasses import dataclass, field
from importlib import import_module
import json
from pathlib import Path
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

from .parameters import parameters, validate_fields
from .markers import validate_markers
from .stimuli import validate_declaration

ROOT = Path(__file__).resolve().parent
KINDS = ("paradigms", "algorithms", "feedback")


@dataclass(frozen=True)
class SignalInfo:
    """Source metadata in column order. No filenames, labels or future samples."""
    rate: float
    channels: tuple[str, ...]
    unit: str
    frequencies: tuple[float, ...] = ()
    modality: str = "generic"


class SignalSource(Protocol):
    """One finite offline segment. Only info goes to modules, never the source."""

    info: SignalInfo
    sample_count: int
    dtype: np.dtype
    onset: int
    annotations: dict

    def read(self, start: int, stop: int) -> NDArray:
        """Return [start, stop) in source samples, shape (stop-start, channels)."""
        ...


@dataclass(frozen=True)
class Prediction:
    """Use JSON values. Only decision=None means no new output."""
    value: float | str | list | None
    score: float | None = None
    decision: float | str | list | None = None
    details: dict = field(default_factory=dict)


class Algorithm(Protocol):
    """Per attempt by default. Implement reset_trial() to reuse one model per session."""

    def predict(self, window: NDArray) -> Prediction:
        """Consume one complete [samples, channels] window."""
        ...


class Paradigm(Protocol):
    """Created once per session. Optional timing fields live in CuedParadigm.

    An optional draw(painter, rect, scene) replaces the participant's picture. See bci.drawing.Scene.
    """

    def after_decision(self, decision) -> Literal["feedback", "running"]: ...


class Feedback(Protocol):
    """Created once per session. Return a preview without sending or playing it."""

    def __call__(self, decision, directory: Path) -> dict: ...


def module_file(kind, name, value):
    """Legacy file parameters are relative to the installed module."""
    return (ROOT / kind / name / value).resolve()


class Registry:
    def __init__(self):
        self.entries = {}
        self.errors = []
        for kind in KINDS:
            for path in sorted((ROOT / kind).glob("*/module.json")):
                try:
                    spec = json.loads(path.read_text(encoding="utf-8"))
                    key = (kind, path.parent.name)
                    if (not isinstance(spec, dict) or spec.get("id") != key[1]
                            or not key[1].isidentifier() or not path.with_name("module.py").is_file()
                            or any(not isinstance(spec.get(k), str) or not spec[k].strip()
                                   for k in ("name", "version"))):
                        raise ValueError("模块标识、名称、版本或入口无效")
                    validate_fields(spec.get("parameters", {}))
                    if kind == "paradigms":
                        validate_markers(spec.get("markers", {}))
                        validate_declaration(spec.get("stimuli"))
                    self.entries[key] = spec
                except (ValueError, OSError) as exc:
                    self.errors.append(f"{path}: {exc}")

    def requires_frequencies(self, kind, key):
        return self.entries.get((kind, key), {}).get("requires_frequencies", False)

    def feedback_enabled(self, key, output, simulated):
        return not self.requires_frequencies("feedback", key) or (not simulated and output != "channels")

    def create(self, kind, selection, info):
        name = selection["id"]
        if (kind, name) not in self.entries:
            raise ValueError(f"未找到模块 {kind}/{name}")
        if self.requires_frequencies(kind, name) and not info.frequencies:
            raise ValueError(f"{kind}/{name} 需要候选频率，请检查数据源或换用其他模块")
        spec = self.entries[kind, name]
        config = deepcopy(selection.get("config", {}))
        config.update(parameters(spec, config))
        for key, field in spec.get("parameters", {}).items():
            if field["type"] == "file":
                path = module_file(kind, name, config[key])
                if not config[key] or not path.is_file():
                    raise ValueError(f"{kind}/{name}.{key} 找不到文件：{config[key] or '请先选择文件'}")
                config[key] = str(path)
        try:
            module = import_module(f"bci.{kind}.{name}.module")
            if not callable(getattr(module, "create", None)):
                raise TypeError(f"{kind}/{name} 缺少入口 create(config, info)")
            instance = module.create(config, info)
        except ImportError as exc:
            raise RuntimeError(f"无法加载 {kind}/{name}，请检查依赖：{exc}") from exc
        except Exception as exc:
            raise ValueError(f"{kind}/{name} 初始化失败：{exc}") from exc
        method = {"algorithms": "predict", "paradigms": "after_decision", "feedback": "__call__"}[kind]
        if not callable(getattr(instance, method, None)):
            if callable(getattr(instance, "close", None)):
                instance.close()
            raise TypeError(f"{kind}/{name} 的 create 返回值需要实现 {method}")
        return instance
