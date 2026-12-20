"""One directory per run. Keep raw samples readable by core.eeg_sources."""
from contextlib import ExitStack
from datetime import datetime
import json
from time import perf_counter
from uuid import uuid4

import h5py


class Record:
    def __init__(self, root, source, snapshot):
        now = datetime.now().astimezone()
        snapshot = dict(snapshot, started_at=now.isoformat(timespec="seconds"))
        name = now.strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex[:8]
        self.directory = root / name
        self.directory.mkdir(parents=True)
        with ExitStack() as stack:
            self.save("snapshot.json", snapshot)
            self.log = stack.enter_context((self.directory / "events.jsonl").open("x", encoding="utf-8"))
            self.file = stack.enter_context(h5py.File(self.directory / "session.h5", "x"))
            info = source.info
            self.file.create_group("metadata").attrs.update({
                "srate": info.rate, "channel_names": ",".join(info.channels),
                "frequencies": json.dumps(info.frequencies), "unit": info.unit,
                "modality": info.modality, "stimulus_onset": source.onset, "status": "running",
            })
            self.file["metadata"].attrs["marker_table"] = json.dumps(snapshot["markers"], ensure_ascii=False)
            self.markers = self.file.create_dataset("markers", (0,), maxshape=(None,),
                                                    dtype=h5py.string_dtype("utf-8"))
            self.sequence = 0
            self.flush_step = max(1, round(5 * info.rate))
            self.next_flush = self.flush_step
            cols = len(info.channels)
            self.raw = self.file.create_dataset("raw_signal", (0, cols), maxshape=(None, cols),
                                                dtype=source.dtype, chunks=True)
            # HDF5 hard link keeps the legacy reader working without a second copy.
            self.file["raw_eeg"] = self.raw
            self.attempts = self.file.create_dataset("attempts", (0,), maxshape=(None,),
                                                     dtype=h5py.string_dtype("utf-8"))
            self.stack = stack.pop_all()
            self.started = perf_counter()

    def save(self, name, data):
        (self.directory / name).write_text(
            json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")

    def append(self, samples):
        start = len(self.raw)
        self.raw.resize(start + len(samples), axis=0)
        try:
            self.raw[start:] = samples
        except Exception:
            # A failed write must not leave zero-filled rows looking like acquired signal.
            self.raw.resize(start, axis=0)
            raise
        if len(self.raw) >= self.next_flush:
            self.file.flush()
            self.next_flush = len(self.raw) + self.flush_step

    def event(self, kind, sample, **data):
        row = dict(seq=self.sequence + 1, event=kind, sample=sample,
                   elapsed_s=round(perf_counter() - self.started, 6), **data)
        line = json.dumps(row, ensure_ascii=False, allow_nan=False)
        if kind == "marker":
            self.markers.resize(len(self.markers) + 1, axis=0)
            self.markers[-1] = line
        self.log.write(line + "\n")
        self.log.flush()
        self.sequence += 1
        return row

    def end_attempt(self, row):
        self.attempts.resize(len(self.attempts) + 1, axis=0)
        self.attempts[-1] = json.dumps(row, ensure_ascii=False, allow_nan=False)
        self.file.flush()

    def finish(self, summary, performance):
        with self.stack:
            self.file.flush()
            try:
                self.save("performance.json", performance)
                self.save("summary.json", summary)
                self.event("end", summary["samples"], status=summary["status"], error=summary["error"])
            except Exception:
                self.file["metadata"].attrs["status"] = "failed"
                raise
            self.file["metadata"].attrs["status"] = summary["status"]
