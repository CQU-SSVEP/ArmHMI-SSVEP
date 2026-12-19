"""Translate a complete signal window to a prediction and optional new decision."""
import numpy as np

from core.ssvep_decoder import Decoder
from bci.modules import Prediction


class CcaAlgorithm:
    def __init__(self, mode, config, info):
        self.required = int(config.get("confirmations", 3))
        threshold = config.get("threshold", 0.4)
        if self.required < 1 or not 0 <= threshold <= 1:
            raise ValueError("确认窗数须大于零，阈值范围 0～1")
        if len(info.frequencies) < 2:
            raise ValueError("解码需要至少两个候选频率")
        self.decoder = Decoder(info.frequencies, info.rate, {
            "decoder_type": mode, "window_sec": config["window_s"],
            "confidence_threshold": threshold, "n_harmonics": 2,
            "enable_bandpass": True, "bandpass_low": 3., "bandpass_high": 40.,
            "bandpass_order": 4, "enable_notch": True, "notch_freq": 50., "notch_bw": 2.,
        })
        self.reset_trial()

    def reset_trial(self):
        self.candidate = None
        self.streak = 0
        self.last = None

    def predict(self, window):
        out = self.decoder.classify(window)
        if out is None:
            self.candidate, self.streak = None, 0
            return Prediction(None)
        index, score, scores = out
        best = self.decoder.frequencies[int(np.argmax(scores))]
        self.streak = (self.streak + 1 if best == self.candidate else 1) if index is not None else 0
        self.candidate = best if index is not None else None
        decision = None
        if self.streak >= self.required and best != self.last:
            self.last = decision = best
        return Prediction(best, score, decision, {"streak": self.streak, "scores": scores.tolist()})
