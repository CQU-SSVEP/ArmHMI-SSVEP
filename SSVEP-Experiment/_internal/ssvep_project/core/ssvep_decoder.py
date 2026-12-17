"""基于正弦参考模板和本地校准的 SSVEP 解码。

无校准算法支持：
- SCCA / FBSCCA：子空间法的 CCA 及其滤波器组版本（逐通道标准化、秩截断）。
- CCA / FBCCA：经典 CCA（Lin 等，2006）与滤波器组 CCA（Chen 等，2015）。
- FBTRCA：带本地校准的滤波器组任务相关成分分析。
"""

from functools import lru_cache

import numpy as np
from scipy import linalg, signal


def _subspace(data):
    centered = data - data.mean(axis=0)
    deviation = centered.std(axis=0)
    scaled = centered / np.where(deviation > 1e-9, deviation, 1.0)
    vectors, values, _ = linalg.svd(scaled, full_matrices=False, check_finite=False)
    rank = np.count_nonzero(values > values[0] * 1e-4)
    return vectors[:, :min(rank, 12, len(data) // 5)]


def _canonical_basis(data):
    """返回去均值后列空间的正交基，用于经典 CCA 的典型相关计算。"""
    centered = np.asarray(data, dtype=np.float64)
    centered = centered - centered.mean(axis=0)
    vectors, values, _ = linalg.svd(centered, full_matrices=False, check_finite=False)
    if not len(values) or values[0] <= 0.0:
        return vectors[:, :0]
    tolerance = values[0] * max(centered.shape) * np.finfo(np.float64).eps
    rank = int(np.count_nonzero(values > tolerance))
    return vectors[:, :rank]


class Decoder:
    def __init__(self, frequencies, rate, options, *, simulation=False):
        self.frequencies = tuple(frequencies)
        self.rate = rate
        if not self.frequencies or max(self.frequencies) >= rate / 2:
            raise ValueError("EEG 采样率必须大于最高刺激频率的两倍。")
        self.mode = "scca" if simulation else options["decoder_type"]
        window = max(1.0, options["window_sec"]) if simulation else options["window_sec"]
        self.samples = max(20, round(window * rate))
        self.threshold = max(0.50, options["confidence_threshold"]) if simulation else options["confidence_threshold"]
        self.harmonics = options["n_harmonics"]
        self.car = not simulation and options.get("enable_car", False)
        self.filters = []
        self.bank = []
        self.calibration = [[] for _ in self.frequencies] if self.mode == "fbtrca" else []
        self.trained = []
        if simulation:
            return

        nyquist = rate / 2
        low = options["bandpass_low"]
        high = min(options["bandpass_high"], 0.95 * nyquist)
        if options["enable_bandpass"]:
            if not 0 < low < high:
                raise ValueError("带通滤波上下限需符合当前采样率。")
            self.filters.append(signal.butter(options["bandpass_order"], (low, high), fs=rate, btype="bandpass", output="sos"))
        notch = options["notch_freq"]
        if options["enable_notch"] and 0 < notch < nyquist:
            numerator, denominator = signal.iirnotch(notch, notch / options["notch_bw"], fs=rate)
            self.filters.append(signal.tf2sos(numerator, denominator))
        if self.mode in ("fbscca", "fbtrca"):
            top = min(88.0, 0.94 * nyquist)
            if options["enable_bandpass"]:
                top = min(top, high)
            lower = max(2.0, min(self.frequencies) * 0.65)
            self.bank = [signal.butter(3, (edge, top), fs=rate, btype="bandpass", output="sos")
                         for edge in (lower, lower * 2, lower * 3, lower * 4) if edge + 4 < top]
        elif self.mode == "fbcca":
            # Chen 等 (2015) 的滤波器组：第 k 个子带为 [8k, top] Hz，4 阶 Chebyshev I 型零相位滤波。
            top = min(88.0, 0.94 * nyquist)
            if options["enable_bandpass"]:
                top = min(top, high)
            self.bank = [signal.cheby1(4, 0.5, (edge, top), fs=rate, btype="bandpass", output="sos")
                         for edge in (8.0, 16.0, 24.0, 32.0, 40.0) if edge + 4 < top]

    @staticmethod
    def _filter(data, sos):
        return signal.sosfiltfilt(sos, data, axis=0, padlen=min(len(data) - 1, 6 * len(sos) + 3))

    def _bands(self, data):
        data = np.asarray(data, dtype=np.float64)
        for sos in self.filters:
            data = self._filter(data, sos)
        if self.car and data.shape[1] > 1:
            data = data - data.mean(axis=1, keepdims=True)
        return [self._filter(data, sos) for sos in self.bank] if self.bank else [data]

    @lru_cache(maxsize=12)
    def _reference(self, count):
        time = np.arange(count) / self.rate
        references = []
        for frequency in self.frequencies:
            harmonics = np.arange(1, self.harmonics + 1) * frequency
            phase = 2 * np.pi * time[:, None] * harmonics[harmonics < self.rate / 2]
            references.append(_subspace(np.column_stack((np.sin(phase), np.cos(phase)))))
        return references

    def _cca_scores(self, bands):
        references = self._reference(len(bands[0]))
        scores = []
        for band in bands:
            basis = _subspace(band)
            scores.append([float(linalg.norm(basis.T @ target, 2)) if basis.shape[1] else 0.0
                           for target in references])
        return scores

    def _canonical_scores(self, bands):
        """经典 CCA：各子带与各候选频率参考模板的最大典型相关系数。

        EEG 与参考模板先各自去均值并取列空间正交基 Qx、Qy，
        ``‖Qxᵀ Qy‖₂`` 即 Σxx^(-1/2) Σxy Σyy^(-1/2) 的最大奇异值（最大典型相关），
        结果落在 [0, 1]，不依赖通道标准化或秩截断。
        """
        references = self._reference(len(bands[0]))
        scores = []
        for band in bands:
            basis = _canonical_basis(band)
            scores.append([float(linalg.norm(basis.T @ target, 2)) if basis.shape[1] else 0.0
                           for target in references])
        return scores

    def add_calibration_trial(self, data, index):
        if len(data) != self.samples or not np.isfinite(data).all():
            return False
        self.calibration[index].append(np.asarray(data, dtype=np.float64).copy())
        return True

    def finish_calibration(self):
        if any(len(epochs) < 2 for epochs in self.calibration):
            return False
        for epochs in self.calibration:
            repetitions = np.asarray([self._bands(epoch) for epoch in epochs])
            repetitions -= repetitions.mean(axis=2, keepdims=True)
            templates = []
            for band_index in range(repetitions.shape[1]):
                group = repetitions[:, band_index]
                within = np.einsum("ntc,ntd->cd", group, group)
                combined = group.sum(axis=0)
                between = combined.T @ combined - within
                within += np.eye(within.shape[0]) * max(1e-6, np.trace(within) * 1e-6)
                last = within.shape[0] - 1
                _, weight = linalg.eigh(between, within, subset_by_index=(last, last), check_finite=False)
                weight = weight[:, 0]
                template = group.mean(axis=0) @ weight
                templates.append((weight, template))
            self.trained.append(templates)
        self.calibration.clear()
        return True

    def _template_scores(self, bands):
        scores = []
        for band_index, band in enumerate(bands):
            row = []
            for frequency, templates in zip(self.frequencies, self.trained):
                weight, template = templates[band_index]
                projected = band @ weight
                projected -= projected.mean()
                energy = np.linalg.norm(projected) * np.linalg.norm(template)
                lag = min(len(projected) - 1, round(self.rate / (2 * frequency)))
                center = len(projected) - 1
                similarity = signal.correlate(projected, template, method="fft")
                row.append(float(np.max(np.abs(similarity[center - lag:center + lag + 1]))) / energy if energy > 1e-9 else 0.0)
            scores.append(row)
        return scores

    def classify(self, data):
        minimum = self.samples if self.trained else max(20, self.samples // 2)
        if len(data) < minimum or not np.isfinite(data).all():
            return None
        bands = self._bands(data)
        if self.trained:
            scores_by_band = self._template_scores(bands)
        elif self.mode in ("cca", "fbcca"):
            scores_by_band = self._canonical_scores(bands)
        else:
            scores_by_band = self._cca_scores(bands)
        if self.mode == "fbcca":
            # Chen 等 (2015)：w(k) = k^-1.25 + 0.25，ρ = Σ w(k) ρ_k²。
            # 这里除以 Σw 并开方，使分数仍为 [0, 1] 的相关尺度（与阈值可比），
            # 与原始加权平方和仅差一个与频率无关的常数，argmax 完全一致。
            weights = 1.0 / np.arange(1, len(bands) + 1) ** 1.25 + 0.25
            scores = np.sqrt(np.average(np.square(scores_by_band), axis=0, weights=weights))
        else:
            weights = 1 / np.arange(1, len(bands) + 1) ** 1.3
            scores = np.average(scores_by_band, axis=0, weights=weights)
        scores = np.clip(scores, 0.0, 1.0)
        best = int(np.argmax(scores))
        confidence = float(scores[best])
        return best if confidence >= self.threshold else None, confidence, scores
