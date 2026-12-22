"""Finite offline sources. Plans cannot select live drivers or import arbitrary code."""
from pathlib import Path

from bci.modules import SignalSource
from .replay import load_trial
from .simulated import Simulated


def source_kind(item):
    if not isinstance(item, dict):
        raise ValueError("数据源配置应为对象")
    kind = item.get("kind", "file")
    if kind not in ("file", "simulated"):
        raise ValueError(f"不支持的数据源 {kind}，仅支持文件或离线模拟")
    return kind


def validate_source(item, samples, *, allow_missing=False):
    kind = source_kind(item)
    if type(item.get("trial")) is not int or item["trial"] < 1:
        raise ValueError("试次编号无效")
    if "stimulus" in item and not isinstance(item["stimulus"], str):
        raise ValueError("的 stimulus 应为刺激名称")
    if kind == "simulated":
        if "file" in item:
            raise ValueError("模拟信号不能同时选择文件")
        Simulated(item)
        return
    if not isinstance(item.get("file"), str) or not item["file"]:
        raise ValueError("需要指定信号文件")
    if not allow_missing and not Path(item["file"]).is_file():
        raise ValueError(f"找不到文件 {item.get('file', '')}")
    if Path(item["file"]).parent == samples and item["trial"] > 15:
        raise ValueError("内置样本只有 15 个试次")


def open_source(item) -> SignalSource:
    if source_kind(item) == "simulated":
        return Simulated(item)
    return load_trial(Path(item["file"]), item["trial"])
