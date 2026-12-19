"""Deterministic, unitless test signals. No physiological model or target labels."""
import math

import numpy as np

from bci.modules import SignalInfo


class Simulated:
    dtype = np.dtype("float64")
    onset = 0

    def __init__(self, item):
        for key, low, high in (("rate", 32, 10000), ("channels", 1, 128), ("seed", 0, 2**31 - 1)):
            if type(item.get(key)) is not int or not low <= item[key] <= high:
                raise ValueError(f"模拟信号的 {key} 应为 {low}～{high} 的整数")
        duration = item.get("duration_s")
        if type(duration) not in (int, float) or not math.isfinite(duration) or not 0 < duration <= 3600:
            raise ValueError("模拟信号时长应大于 0 秒且不超过 3600 秒")
        names = tuple(f"CH {i+1}" for i in range(item["channels"]))
        self.info = SignalInfo(item["rate"], names, "a.u.", modality="simulation")
        self.sample_count = round(duration * self.info.rate)
        if not self.sample_count:
            raise ValueError("模拟信号不足一个采样点")
        self.annotations = {}
        self.seed = (item["seed"], item["trial"])

    def read(self, start, stop):
        # One PCG64 draw per value. Jump to the requested sample so timing,
        # pauses and chunk size cannot change the waveform.
        count = len(self.info.channels)
        stream = np.random.PCG64(self.seed)
        stream.advance(start * count)
        noise = np.random.Generator(stream).random((stop - start, count)) - .5
        t = np.arange(start, stop)[:, None] / self.info.rate
        phase = np.arange(count) * 2.4
        envelope = .65 + .35 * np.sin(2 * np.pi * .3 * t + phase)
        return envelope * np.sin(2 * np.pi * 6 * t + phase) + .15 * noise
