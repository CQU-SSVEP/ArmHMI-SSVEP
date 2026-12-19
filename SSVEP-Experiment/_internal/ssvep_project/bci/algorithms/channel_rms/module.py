"""Per-channel root mean square for checking a signal pipeline."""
import numpy as np

from bci.modules import Prediction


class ChannelRMS:
    def __init__(self, remove_mean=False):
        self.remove_mean = remove_mean

    def predict(self, window):
        if self.remove_mean:
            window = window - window.mean(axis=0, dtype=np.float64)
        rms = np.sqrt(np.mean(np.square(window, dtype=np.float64), axis=0)).tolist()
        return Prediction(value=rms, decision=rms)


def create(config, info):
    return ChannelRMS(config.get("remove_mean", False))
