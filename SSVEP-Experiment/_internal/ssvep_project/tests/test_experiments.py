"""Replay experiment lifecycle with actual S01 files, including a racing inference."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

import h5py
import numpy as np
from scipy.io import loadmat

from bci.devices.replay import load_trial
from bci.plans import DEMO_PLAN, read_plan, save_plan, validate
from bci.session import Session


def log(s):
    return [json.loads(line) for line in (s.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]


class ExperimentTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = read_plan(DEMO_PLAN)

    def start(self, plan=None):
        s = Session(plan or self.plan, self.root, subject="S01")
        self.addCleanup(s.finish)
        return s

    def step(self, s):
        if s.pending:
            s.pending.result(timeout=10)
            s.advance(s.clock)
        elif s.rest_end:
            s.advance(s.rest_end)
        elif s.algorithm and s.phase in ("cue", "running"):
            s.advance(s.cue + min(s.next_end, s.total))
        else:
            s.advance(s.cue + s.total)

    def complete(self, s):
        for _ in range(150):
            if s.done:
                break
            self.step(s)
        self.assertTrue(s.done)

    def test_plan_paths_order_and_snapshot(self):
        self.plan["trials"].reverse()
        path = self.root / "plans" / "reverse.json"
        save_plan(self.plan, path)
        self.assertIn("@samples/", path.read_text(encoding="utf-8"))
        restored = read_plan(path)
        self.assertEqual(restored, self.plan)
        s = self.start(restored)
        restored["trials"].clear()
        self.complete(s)
        snapshot = json.loads((s.directory / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["subject"], "S01")
        self.assertEqual(snapshot["plan"], self.plan)
        self.assertEqual([a["decision"] for a in s.attempts], [13.75, 9.75, 13.25])
        self.assertEqual([e["execution"] for e in s.feedback_events], [1, 1, 2, 2, 3, 3])
        self.assertEqual(s.summary["samples"], 3342)

    def test_bad_trial_rejected_before_record_created(self):
        self.plan["trials"][1]["trial"] = 23
        with self.assertRaises(ValueError):
            self.start()
        self.assertFalse(list(self.root.iterdir()))
        self.plan["trials"] = []
        with self.assertRaises(ValueError):
            validate(self.plan)

    def test_cue_rest_and_transition(self):
        s = self.start()
        s.advance(s.cue - 1)
        self.assertEqual((s.phase, len(s.record.raw)), ("cue", 0))
        s.advance(s.cue)
        self.assertEqual((s.phase, s.position), ("running", 0))
        for _ in range(6):
            self.step(s)
        self.assertEqual(s.phase, "feedback")
        s.advance(s.cue + s.total)
        self.assertEqual(s.phase, "rest")
        s.advance(s.rest_end - 1)
        self.assertEqual(s.index, 0)
        s.advance(s.rest_end)
        self.assertEqual((s.phase, s.index, s.position, s.last_decision), ("cue", 1, 0, None))

    def test_pending_confirmation_quarantined_after_pause(self):
        s = self.start()
        for _ in range(4):
            self.step(s)
        started, release = Event(), Event()
        self.addCleanup(release.set)
        predict = s.algorithm.predict

        def delayed(window):
            started.set()
            release.wait(timeout=10)
            return predict(window)

        s.algorithm.predict = delayed
        self.step(s)
        old = s.pending
        self.assertTrue(started.wait(timeout=5))
        s.pause()
        s.advance(99999)
        self.assertEqual(len(s.record.raw), 678)
        s.resume()
        self.assertEqual((s.phase, s.attempt, s.index), ("cue", 2, 0))
        self.assertEqual(s.replay.target_hz, 13.25)
        release.set()
        old.result(timeout=10)
        s.advance(s.cue)
        self.assertEqual(s.feedback_events, [])
        self.assertEqual(s.windows, [])
        self.complete(s)
        late = [e for e in log(s) if e["event"] == "late_prediction"]
        self.assertEqual([(e["execution"], e["decision"]) for e in late], [(1, 13.25)])
        self.assertEqual([e["execution"] for e in s.feedback_events], [2, 2, 3, 3, 4, 4])
        self.assertEqual(s.attempts[1]["windows"], 3)
        self.assertEqual(s.attempts[0]["status"], "interrupted")

    def test_invalid_redo_skip_stop_keep_signal_boundaries(self):
        s = self.start()
        s.advance(s.cue + 451)
        s.mark_invalid()
        s.redo()
        s.advance(s.cue + 80)
        s.skip()
        s.advance(s.cue + 150)
        s.pause()
        s.finish()
        self.assertEqual(s.summary["valid_trials"], 0)
        self.assertEqual([a["status"] for a in s.attempts], ["replaced", "skipped", "interrupted"])
        self.assertEqual(s.attempts[0]["invalid"], True)
        self.assertEqual([a["end"] for a in s.attempts], [451, 531, 681])
        path = s.directory / "session.h5"
        with h5py.File(path) as f:
            self.assertEqual([json.loads(row) for row in f["attempts"]], s.attempts)
        for n, row in enumerate(s.attempts, 1):
            expected = loadmat(s.sources[row["trial"]-1]["file"])["eeg"][:, :, 0].T
            np.testing.assert_array_equal(load_trial(path, n).samples, expected[:row["end"]-row["start"]])

    def test_invalid_without_redo_does_not_erase_decision(self):
        s = self.start()
        s.mark_invalid()
        self.complete(s)
        self.assertEqual(s.summary["valid_trials"], 2)
        self.assertEqual(s.attempts[0]["decision"], 13.25)
        self.assertFalse(s.attempts[0]["valid"])
        self.assertEqual(s.attempts[0]["end"], 1114)

    def test_continuous_resume_resets_buffer_without_rewind(self):
        plan = read_plan()
        plan["paradigm"] = None
        s = self.start(plan)
        s.advance(300)
        s.pause()
        s.resume()
        s.advance(511)
        self.assertIsNone(s.pending)
        s.advance(512)
        self.assertIsNotNone(s.pending)
        self.complete(s)
        self.assertEqual(s.windows[0]["start"], 0)
        self.assertEqual(s.attempts[1]["source_start"], 300)
        self.assertEqual(s.summary["samples"], 1114)
        with h5py.File(s.directory / "session.h5") as f:
            np.testing.assert_array_equal(f["raw_eeg"][:], s.trials[0].samples)

    def test_unconfirmed_trial_cannot_borrow_neighboring_data(self):
        self.plan["algorithm"]["config"]["threshold"] = 1.0
        s = self.start()
        self.complete(s)
        self.assertEqual(s.summary["windows"], 27)
        self.assertFalse(s.feedback_events)
        self.assertEqual([row["windows"] for row in s.attempts], [9, 9, 9])
