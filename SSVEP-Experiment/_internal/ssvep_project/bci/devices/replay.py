"""File adapter for the offline signal interface. Target labels stay out of SignalInfo."""
from dataclasses import dataclass
import json
from pathlib import Path

import h5py
import numpy as np
from scipy.io import loadmat

from core.eeg_sources import open_recording
from bci.modules import SignalInfo


@dataclass(frozen=True)
class Replay:
    samples: np.ndarray
    info: SignalInfo
    onset: int
    target_hz: float | None = None

    @property
    def sample_count(self):
        return len(self.samples)

    @property
    def dtype(self):
        return self.samples.dtype

    @property
    def annotations(self):
        return {"target_hz": self.target_hz} if self.target_hz is not None else {}

    def read(self, start, stop):
        return self.samples[start:stop]


def load_trial(path: Path, trial: int) -> Replay:
    if path.suffix.lower() not in {".mat", ".h5", ".hdf5"}:
        raise ValueError("请选择按目标拆分的 MAT 或本平台的 HDF5 记录")
    source = open_recording(path)
    try:
        if source.target_count != 1:
            raise ValueError("请选择按目标拆分的 MAT 文件")
        onset, unit = source.stimulus_onset, source.unit
        start, end, index = 0, source.sample_count, trial - 1
        count = source.trial_count
        target = None
        modality = "EEG" if source.candidate_frequencies else "generic"
        if path.suffix.lower() == ".mat":
            meta = loadmat(path, variable_names=["stimulus_frequency_hz"])
            if "stimulus_frequency_hz" in meta:
                target = float(meta["stimulus_frequency_hz"].item())
        else:
            with h5py.File(path, "r") as f:
                attrs = f.get("metadata", f).attrs
                onset = int(attrs.get("stimulus_onset", 0))
                unit = str(attrs.get("unit", unit))
                modality = str(attrs.get("modality", modality))
                # An execution is a slice, never decode across a pause or trial boundary.
                if "attempts" in f:
                    count = len(f["attempts"])
                    if 1 <= trial <= count:
                        row = json.loads(f["attempts"][trial-1])
                        start, end, index = row["start"], row["end"], 0
                        onset, target = row["onset"], row.get("target_hz")
        if not 1 <= trial <= count:
            raise ValueError(f"试次范围为 1～{count}")
        data = np.ascontiguousarray(source.read_samples(start, end, None, 0, index))
        info = SignalInfo(source.sample_rate, source.channel_names, unit, source.candidate_frequencies, modality)
        return Replay(data, info, onset, target)
    finally:
        source.close()
