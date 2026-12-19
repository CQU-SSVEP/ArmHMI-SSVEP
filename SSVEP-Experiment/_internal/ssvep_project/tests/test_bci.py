"""Offline integration tests using the supplied Nakanishi recording. No Qt audio or devices."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import wave

import h5py
import numpy as np
from scipy.io import loadmat

from bci.modules import Prediction, Registry
from bci.session import Session, read_plan


def events(directory):
    return [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.plan = read_plan()

    def start(self):
        s = Session(self.plan, self.root)
        self.addCleanup(s.finish)
        return s

    def replay(self):
        s = self.start()
        for cursor in range(0, s.total + 32, 32):
            s.advance(cursor)
            if s.pending:
                s.pending.result(timeout=10)
                s.advance(cursor)
        self.assertTrue(s.done)
        return s

    def test_selection_and_exact_record(self):
        s = self.replay()
        self.assertEqual([w["decision"] for w in s.windows], [None, None, 13.25])
        self.assertEqual([(w["start"], w["end"]) for w in s.windows],
                         [(38, 550), (102, 614), (166, 678)])
        self.assertTrue(all(w["score"] >= .4 and w["value"] == 13.25 for w in s.windows))
        rows = events(s.directory)
        self.assertEqual([r["event"] for r in rows], ["trial_start"] + ["prediction"] * 3
                         + ["phase", "feedback", "feedback", "trial_end", "end"])
        self.assertEqual(rows[4]["phase"], "feedback")
        self.assertEqual([f["window_end"] for f in s.feedback_events], [678, 678])
        self.assertEqual(s.feedback_events[0]["payload"]["frequency"], 13.25)
        with wave.open(str(s.directory / "cue.wav")) as cue:
            self.assertEqual(cue.getframerate(), 24000)
            self.assertTrue(any(cue.readframes(cue.getnframes())))
        expected = loadmat(self.plan["source"]["file"])["eeg"][:, :, 0].T
        with h5py.File(s.directory / "session.h5", "r") as f:
            np.testing.assert_array_equal(f["raw_eeg"][:], expected)
        self.plan["source"]["file"] = str(s.directory / "session.h5")
        repeated = self.replay()
        self.assertNotEqual(repeated.directory, s.directory)
        self.assertEqual([w["score"] for w in repeated.windows], [w["score"] for w in s.windows])
        self.assertEqual(repeated.last_decision, 13.25)

    def test_no_decision_no_feedback(self):
        self.plan["algorithm"]["config"]["threshold"] = 1.0
        s = self.replay()
        self.assertEqual(len(s.windows), 9)
        self.assertIsNone(s.last_decision)
        self.assertFalse(s.feedback_events)
        self.assertFalse((s.directory / "cue.wav").exists())

    def test_no_paradigm_keeps_sliding_with_independent_output(self):
        self.plan["paradigm"] = None
        self.plan["feedback"] = self.plan["feedback"][:1]
        s = self.replay()
        self.assertEqual(len(s.windows), 9)
        self.assertEqual([f["module"] for f in s.feedback_events], ["target_highlight"])
        self.assertFalse((s.directory / "cue.wav").exists())
        self.assertNotIn("feedback/audio_cue", (s.directory / "snapshot.json").read_text(encoding="utf-8"))

    def test_algorithm_swap(self):
        self.plan["algorithm"]["id"] = "scca"
        s = self.replay()
        self.assertEqual(s.last_decision, 13.25)
        self.assertEqual(len(s.windows), 7)

    def test_no_lookahead_stop_and_fresh_session(self):
        s = self.start()
        self.assertFalse(s.advance(549))
        self.assertIsNone(s.pending)
        original = s.algorithm.predict
        inputs = []

        def observe(window):
            inputs.append(window.copy())
            return original(window)

        s.algorithm.predict = observe
        for end in (550, 614, 678):
            s.advance(end)
            s.pending.result(timeout=10)
            if end != 678:
                s.advance(end)
        np.testing.assert_array_equal(inputs[-1], s.replay.samples[166:678])
        s.finish()
        self.assertFalse(s.advance(s.total))
        self.assertEqual(s.summary["status"], "stopped")
        self.assertFalse(s.feedback_events)
        self.assertEqual(len(s.windows), 2)
        with h5py.File(s.directory / "session.h5", "r") as f:
            self.assertEqual(f["raw_eeg"].shape, (678, 8))
        self.assertEqual(len(self.replay().windows), 3)

    def test_discovery_and_no_algorithm_do_not_import_algorithms(self):
        self.plan.update(algorithm=None, paradigm=None, feedback=[])
        with patch("bci.modules.import_module", side_effect=AssertionError("unexpected import")):
            self.assertIn(("algorithms", "fbscca"), Registry().entries)
            s = self.replay()
        self.assertEqual(s.position, 1114)
        self.assertFalse(s.windows)

    def test_zero_is_a_decision(self):
        self.plan["feedback"] = []
        s = self.start()
        s.algorithm.predict = lambda window: Prediction([0., 0.], decision=0)
        s.advance(550)
        s.pending.result(timeout=10)
        s.advance(551)
        self.assertEqual(s.last_decision, 0)
        self.assertEqual(s.phase, "feedback")

    def test_invalid_setup_never_starts_recording(self):
        self.plan["algorithm"]["id"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.start()
        self.assertFalse(list(self.root.iterdir()))


if __name__ == "__main__":
    unittest.main()
