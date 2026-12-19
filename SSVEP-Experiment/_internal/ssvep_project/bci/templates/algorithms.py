"""示例频谱算法，仅演示接口。能量占比不是正确概率。"""
import numpy as np

from bci.modules import Algorithm, Prediction, SignalInfo


class Spectrum:
    def __init__(self, config, info):
        self.frequencies = info.frequencies
        self.minimum = config.get("min_share", .25)
        if not 0 <= self.minimum <= 1:
            raise ValueError("min_share 应在 0～1 之间")
        count = round(info.rate * config["window_s"])
        times = np.arange(count) / info.rate
        self.basis = np.exp(-2j * np.pi * np.outer(self.frequencies, times))

    def predict(self, window):
        # window 为样本 × 通道。可将下面的计算替换为自己的预处理和模型推理。
        centered = window - window.mean(axis=0)
        power = (np.abs(self.basis @ centered) ** 2).sum(axis=1)
        if not power.sum():
            return Prediction(None)
        shares = power / power.sum()
        best = int(shares.argmax())
        frequency = self.frequencies[best]
        score = float(shares[best])
        decision = frequency if score >= self.minimum else None
        return Prediction(frequency, score, decision, {"scores": shares.tolist()})


def create(config: dict, info: SignalInfo) -> Algorithm:
    if not info.frequencies:
        raise ValueError("频谱示例需要候选频率")
    return Spectrum(config, info)
