"""Filters for the operator's view only. Saved signals and algorithm input never pass through here."""
from dataclasses import dataclass

import numpy as np
from scipy.signal import butter, iirnotch, sosfilt, sosfilt_zi, sosfiltfilt, tf2sos

MAINS = 50.
PRESETS = (("不滤波", None, None), ("1～40 Hz", 1., 40.), ("5～45 Hz（SSVEP）", 5., 45.),
           ("8～30 Hz（运动想象）", 8., 30.))
NOTE = "只改变显示，不改变保存的数据和解码"


@dataclass(frozen=True)
class DisplayFilter:
    low: float | None = None
    high: float | None = None
    notch: bool = False

    def __bool__(self):
        return self.low is not None or self.high is not None or self.notch

    def sections(self, rate):
        """Second-order sections, or None when nothing in this band can be removed at this rate."""
        limit = .475 * rate
        low, high = self.low, self.high
        if low is not None and high is not None and low >= high:
            raise ValueError("下限应低于上限")
        if low is not None and not 0 < low < limit:
            raise ValueError(f"下限应在 0～{limit:g} Hz 之间")
        if high is not None and high <= 0:
            raise ValueError("上限应大于 0 Hz")
        parts = []
        if high is not None and high >= limit:
            high = None  # the recording holds nothing above this
        if low is not None and high is not None:
            parts.append(butter(4, (low, high), "bandpass", fs=rate, output="sos"))
        elif low is not None:
            parts.append(butter(4, low, "highpass", fs=rate, output="sos"))
        elif high is not None:
            parts.append(butter(4, high, "lowpass", fs=rate, output="sos"))
        if self.notch and MAINS < limit:
            parts.append(tf2sos(*iirnotch(MAINS, 25, fs=rate)))
        return np.concatenate(parts) if parts else None

    def margin(self, rate):
        """Extra samples to read on each side, so that the edges of a view settle outside it."""
        return round(2 * rate) if self else 0

    def zero_phase(self, data, rate):
        """Filter a stored segment without delay. data is [samples, channels]."""
        sections = self.sections(rate)
        if sections is None or len(data) < 2:
            return data
        data = np.asarray(data, dtype=float)
        return sosfiltfilt(sections, data, axis=0, padlen=min(len(data) - 1, round(rate)))


class LiveFilter:
    """The same bands for a running signal. Each sample is filtered once, as it arrives."""

    def __init__(self, display, rate, first):
        self.sections = display.sections(rate)
        if self.sections is not None:
            # Start from the first value, otherwise a large electrode offset rings for seconds.
            self.state = sosfilt_zi(self.sections)[:, :, None] * np.asarray(first, dtype=float)

    def __call__(self, block):
        if self.sections is None or not len(block):
            return block
        block, self.state = sosfilt(self.sections, np.asarray(block, dtype=float), axis=0, zi=self.state)
        return block
