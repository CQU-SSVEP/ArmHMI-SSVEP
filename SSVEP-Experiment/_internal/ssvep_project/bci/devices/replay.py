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


@dataclass
class RecordedSegment:
    """Keep only metadata during preflight. Read one HDF5 execution in slices."""
    path: Path
    start: int
    sample_count: int
    dtype: np.dtype
    info: SignalInfo
    onset: int
    labels: dict
    marker_table: dict
    marker_range: tuple
    file: h5py.File | None = None

    @property
    def annotations(self):
        """What the recorded trial asked for, as the original run labelled it."""
        return dict(self.labels)

    @property
    def samples(self):
        # Compatibility for tools explicitly requesting the complete execution.
        with h5py.File(self.path, "r") as f:
            return f["raw_eeg"][self.start:self.start + self.sample_count]

    def _open(self):
        if self.file is None:
            self.file = h5py.File(self.path, "r")
        return self.file

    def read(self, start, stop):
        return self._open()["raw_eeg"][self.start + start:self.start + stop]

    def recorded_markers(self):
        for index in range(*self.marker_range):
            row = json.loads(self._open()["markers"][index])
            yield row["sample"] - self.start, row

    def close(self):
        if self.file is not None:
            self.file.close()
            self.file = None


def load_trial(path: Path, trial: int) -> Replay | RecordedSegment:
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
                marker_range = (0, 0)
                labels = {}
                # An execution is a slice, never decode across a pause or trial boundary.
                if "attempts" in f:
                    count = len(f["attempts"])
                    if 1 <= trial <= count:
                        row = json.loads(f["attempts"][trial-1])
                        start, end = row["start"], row["end"]
                        onset = row["onset"]
                        labels = {key: row[key] for key in ("target_hz", "target") if row.get(key) is not None}
                        marker_range = row.get("marker_range", marker_range)
                if not 1 <= trial <= count:
                    raise ValueError(f"试次范围为 1～{count}")
                if not 0 <= start <= end <= source.sample_count:
                    raise ValueError("记录的执行区间超出原始数据长度")
                if not 0 <= marker_range[0] <= marker_range[1] <= len(f.get("markers", ())):
                    raise ValueError("记录的标记区间超出数据长度")
                info = SignalInfo(source.sample_rate, source.channel_names, unit,
                                  source.candidate_frequencies, modality)
                return RecordedSegment(path, start, end-start, f["raw_eeg"].dtype, info, onset, labels,
                                       json.loads(attrs.get("marker_table", "{}")), tuple(marker_range))
        if not 1 <= trial <= count:
            raise ValueError(f"试次范围为 1～{count}")
        data = np.ascontiguousarray(source.read_samples(start, end, None, 0, index))
        info = SignalInfo(source.sample_rate, source.channel_names, unit, source.candidate_frequencies, modality)
        return Replay(data, info, onset, target)
    finally:
        source.close()
