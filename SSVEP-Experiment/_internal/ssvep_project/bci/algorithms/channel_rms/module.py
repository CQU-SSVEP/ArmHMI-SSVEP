"""Per-channel root mean square for checking a signal pipeline."""
import numpy as np

from bci.modules import Prediction


class ChannelRMS:
    def predict(self, window):
        rms = np.sqrt(np.mean(np.square(window, dtype=np.float64), axis=0)).tolist()
        return Prediction(value=rms, decision=rms)


def create(config, info):
    return ChannelRMS()
