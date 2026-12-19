"""Verify both offline inputs against the same clock, recorder and module contracts."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import h5py
import numpy as np

from bci.devices.sources import open_source
from bci.modules import Prediction
from bci.plans import SIMULATED_PLAN, read_plan, save_plan
from bci.session import Session


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.plan = read_plan(SIMULATED_PLAN)

    def start(self):
        s = Session(self.plan, self.root)
        self.addCleanup(s.finish)
        return s

    def complete(self, s):
        for _ in range(200):
            if s.done:
                return
            if s.pending:
                s.pending.result(timeout=5)
            s.advance(s.next_tick())
        self.fail("session stalled")

    def test_seed_and_trial_are_reproducible_independent_of_chunk_size(self):
        path = self.root / "copy.json"
        save_plan(self.plan, path)
        item = read_plan(path)["source"]
        self.assertEqual(item, self.plan["source"])
        self.assertNotIn("file", item)
        source = open_source(item)
        self.assertFalse(source.info.frequencies)
        self.assertFalse(source.annotations)
        raw = source.read(0, 1536)
        parts = [source.read(a, b) for a, b in [(0, 1), (1, 213), (213, 1536)]]
        np.testing.assert_array_equal(raw, np.concatenate(parts))
        for change in (dict(seed=43), dict(trial=2)):
            self.assertFalse(np.array_equal(raw, open_source(dict(item, **change)).read(0, 1536)))

    def test_only_elapsed_blocks_are_read_and_recorded_once(self):
        s = self.start()
        with patch.object(s.source, "read", wraps=s.source.read) as read:
            s.advance(127)
            self.assertIsNone(s.pending)
            self.assertEqual(len(s.record.raw), 127)
            s.advance(128)
            s.pending.result(timeout=5)
            s.advance(128)
            s.advance(221)
            self.assertEqual([call.args for call in read.call_args_list], [(0, 127), (127, 128), (128, 221)])
            self.assertEqual(s.windows[0]["end"], 128)
            self.assertEqual(len(s.feedback_events), 1)

    def test_simulation_and_recording_have_identical_windows_and_vectors(self):
        first = self.start()
        self.complete(first)
        self.assertEqual([w["start"] for w in first.windows], list(range(0, 1409, 64)))
        self.assertEqual(first.summary["feedback"], 23)
        self.assertEqual(len(first.last_decision), 4)
        path = first.directory / "session.h5"
        with h5py.File(path) as f:
            self.assertEqual(f["raw_signal"].id, f["raw_eeg"].id)
            signal = f["raw_signal"][:]
            np.testing.assert_array_equal(signal, first.source.read(0, 1536))
            for w in first.windows:
                expected = np.sqrt((signal[w["start"]:w["end"]] ** 2).mean(axis=0))
                np.testing.assert_allclose(w["decision"], expected)
        self.plan["source"] = dict(file=str(path), trial=1)
        second = self.start()
        self.complete(second)
        self.assertEqual(first.info, second.info)
        self.assertEqual(first.summary, second.summary)
        self.assertEqual([w["decision"] for w in first.windows], [w["decision"] for w in second.windows])
        for s, kind in ((first, "simulated"), (second, "file")):
            snapshot = json.loads((s.directory / "snapshot.json").read_text(encoding="utf8"))
            self.assertEqual(snapshot["source_kinds"], [kind])
            self.assertFalse(snapshot["external_output"])
            self.assertTrue(all(e["status"] == "preview" for e in s.feedback_events))

    def test_continuous_pause_preserves_samples_and_resets_first_window(self):
        s = self.start()
        s.advance(73)
        s.pause()
        s.resume()
        self.complete(s)
        self.assertEqual([a["status"] for a in s.attempts], ["interrupted", "complete"])
        self.assertEqual(s.attempts[-1]["source_start"], 73)
        self.assertEqual(s.windows[0]["start"], 0)
        with h5py.File(s.directory / "session.h5") as f:
            data = f["raw_signal"][:]
        np.testing.assert_array_equal(data, s.source.read(0, 1536))
        np.testing.assert_allclose(s.windows[0]["value"], np.sqrt((data[73:201] ** 2).mean(axis=0)))

    def test_generic_classifier_and_feedback_need_no_frequency(self):
        s = self.start()
        s.algorithm.predict = lambda x: Prediction("静息", decision="静息")
        self.complete(s)
        self.assertEqual(s.summary["decision"], "静息")
        self.assertIn("静息", s.feedback_events[-1]["payload"]["text"])

    def test_no_inference_and_legacy_file_plans(self):
        self.plan.update(algorithm=None, feedback=[])
        s = self.start()
        self.complete(s)
        self.assertEqual(s.summary["samples"], 1536)
        self.assertFalse(s.windows)
        legacy = read_plan()["source"]
        a = open_source(legacy)
        b = open_source(dict(legacy, kind="file"))
        np.testing.assert_array_equal(a.read(38, 550), b.read(38, 550))

    def test_legacy_hdf5_without_raw_signal_or_modality(self):
        source = open_source(read_plan()["source"])
        old = self.root / "legacy.h5"
        with h5py.File(old, "w") as f:
            f["raw_eeg"] = source.read(0, source.sample_count)
            f.create_group("metadata").attrs.update(
                srate=source.info.rate, frequencies=json.dumps(source.info.frequencies),
                stimulus_onset=source.onset, channel_names=",".join(source.info.channels))
        self.plan = read_plan()
        self.plan["source"] = dict(file=str(old), trial=1)
        s = self.start()
        self.complete(s)
        self.assertEqual(s.last_decision, 13.25)
        self.assertEqual(s.info.modality, "EEG")
        self.assertEqual([w["end"] for w in s.windows], [550, 614, 678])

    def test_frequency_algorithm_cannot_run_on_unlabelled_simulation(self):
        self.plan["algorithm"] = read_plan()["algorithm"]
        with self.assertRaisesRegex(ValueError, "候选频率"):
            self.start()
        self.assertFalse(list(self.root.iterdir()))

    def test_invalid_sources_fail_before_output(self):
        original = self.plan["source"]
        for change in (dict(kind="live"), dict(channels=0), dict(rate=True), dict(seed=-1),
                       dict(duration_s=.01), dict(duration_s=float("nan")), dict(file="missing.mat")):
            self.plan["source"] = dict(original, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.start()
        self.assertFalse(list(self.root.iterdir()))
