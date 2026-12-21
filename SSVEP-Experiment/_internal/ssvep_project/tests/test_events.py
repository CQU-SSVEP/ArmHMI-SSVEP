"""Offline markers, timing, and long-session integrity."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import h5py
import numpy as np

from bci.modules import Prediction, Registry
from bci.plans import SIMULATED_PLAN, read_plan
from bci.session import HISTORY_LIMIT, Session, preflight


def table(*names):
    return {name: dict(code=i, label=f"标记 {name}") for i, name in enumerate(names)}


def events(s, kind=None):
    with (s.directory / "events.jsonl").open(encoding="utf-8") as log:
        return [r for r in map(json.loads, log) if not kind or r["event"] == kind]


class EventTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = read_plan(SIMULATED_PLAN)

    def start(self, plan=None, registry=None):
        s = Session(plan or self.plan, self.root, registry, clock_mode="fast")
        self.addCleanup(s.finish)
        return s

    def complete(self, s):
        for _ in range(2000):
            if s.done:
                break
            if s.pending:
                s.pending.result(timeout=5)
            s.advance(s.next_tick())
        self.assertTrue(s.done)
        self.assertEqual(s.summary["status"], "complete")

    def test_table_defaults_overrides_and_software_offsets(self):
        plan = read_plan()
        registry = Registry()
        spec = registry.entries["paradigms", "ssvep_selection"]
        spec["markers"] = table("trial_start", "onset", "decision", "feedback", "trial_end")
        self.assertEqual(preflight(plan, registry)["markers"], spec["markers"])
        self.assertEqual(preflight(dict(plan, markers={}), registry)["markers"], {})
        s = self.start(plan, registry)
        spec["markers"]["onset"]["label"] = "后续版本"
        self.complete(s)
        log = events(s)
        self.assertEqual([r["seq"] for r in log], list(range(1, len(log)+1)))
        marks = events(s, "marker")
        self.assertEqual([r["sample"] for r in marks], [0, 38, 678, 678, 678, 1114])
        self.assertEqual([r["code"] for r in marks], [0, 1, 2, 3, 3, 4])
        self.assertEqual(marks[2]["value"], 13.25)
        self.assertTrue(all(r["origin"] == "software" and r["execution"] == 1 for r in marks))
        snapshot = json.loads((s.directory / "snapshot.json").read_text(encoding="utf8"))
        self.assertEqual(snapshot["markers"]["onset"]["label"], "标记 onset")
        with h5py.File(s.directory / "session.h5") as f:
            self.assertEqual([json.loads(x) for x in f["markers"]], marks)
            self.assertEqual(json.loads(f["metadata"].attrs["marker_table"]), snapshot["markers"])
            self.assertEqual(json.loads(f["attempts"][0])["marker_range"], [0, 6])

    def test_historical_markers_do_not_follow_a_new_code_table(self):
        plan = read_plan()
        plan.update(markers=table("note", "trial_end"), algorithm=None, feedback=[])
        s = self.start(plan)
        s.advance(128)
        s.mark("note", "first")
        s.redo()
        s.advance(128)
        s.mark("note", "second")
        self.complete(s)
        plan["source"] = dict(file=str(s.directory / "session.h5"), trial=2)
        plan["markers"] = table("onset")
        repeated = self.start(plan)
        self.complete(repeated)
        original = events(repeated, "source_marker")
        self.assertEqual([(r["sample"], r["source_sample"]) for r in original], [(128, 256), (1114, 1242)])
        self.assertEqual(original[0]["label"], "标记 note")
        self.assertEqual(original[0]["value"], "second")
        self.assertEqual(original[0]["source_execution"], 2)
        self.assertEqual(events(repeated, "marker")[0]["label"], "标记 onset")
        self.assertIsNone(repeated.source.file)

    def test_custom_paradigm_events_and_uncoded_annotations(self):
        class Task:
            def bind_marker(self, mark):
                self.mark = mark

            def after_decision(self, decision):
                self.mark("custom", decision)
                self.mark("detail", {"note": "kept"})
                return "feedback"

        plan = dict(read_plan(), markers=table("custom"))
        with patch("bci.paradigms.ssvep_selection.module.create", return_value=Task()):
            s = self.start(plan)
            self.complete(s)
        self.assertEqual(events(s, "marker")[0]["value"], 13.25)
        self.assertEqual(events(s, "annotation")[0]["value"], {"note": "kept"})
        with self.assertRaises(ValueError):
            s.mark("custom")

    def test_invalid_table_stops_before_recording(self):
        for markers in ([], {"a": {}}, {"a": dict(code=True, label="x")},
                        {"a": dict(code=1, label="a"), "b": dict(code=1, label="b")}):
            self.plan["markers"] = markers
            with self.subTest(markers=markers), self.assertRaises(ValueError):
                self.start()
        self.assertFalse(list(self.root.iterdir()))

    def test_pause_no_algorithm_and_resume_keep_exact_boundaries(self):
        self.plan.update(markers=table("onset", "pause", "resume", "manual"), algorithm=None, feedback=[])
        s = self.start()
        s.advance(73)
        s.mark("manual", 0)
        s.pause()
        with self.assertRaises(ValueError):
            s.mark("manual")
        s.resume()
        self.complete(s)
        marks = events(s, "marker")
        self.assertEqual([r["name"] for r in marks], ["onset", "manual", "pause", "resume"])
        self.assertEqual([r["sample"] for r in marks], [0, 73, 73, 73])
        self.assertEqual([r["execution"] for r in marks], [1, 1, 1, 2])
        self.assertEqual(s.performance.inference.count, 0)
        self.assertEqual(s.performance.peak_backlog, 0)
        self.assertEqual(s.summary["samples"], 1536)

    def test_backlog_report_does_not_skip_windows(self):
        s = self.start()
        s.advance(320)
        s.pending.result(timeout=5)
        self.assertEqual(s.performance.backlog, 3)
        s.submitted -= 1  # Exercise an overdue response without relying on sleep.
        self.complete(s)
        report = json.loads((s.directory / "performance.json").read_text(encoding="utf8"))
        self.assertEqual(report["clock"], "fast")
        self.assertEqual(report["peak_backlog"], 3)
        self.assertGreaterEqual(report["over_budget"], 1)
        self.assertGreaterEqual(report["feedback_over_budget"], 1)
        self.assertGreaterEqual(report["turnaround"]["max_ms"], 1000)
        self.assertEqual(report["dispatch_lag"]["max_ms"], 750)
        self.assertEqual(report["inference"]["count"], 23)
        self.assertEqual(report["feedback"]["count"], 23)
        self.assertEqual([r["end"] for r in events(s, "prediction")], list(range(128, 1537, 64)))

    def test_detached_prediction_never_marks_the_next_execution(self):
        started, release = Event(), Event()

        def predict(window):
            started.set()
            release.wait(timeout=5)
            return Prediction(7, decision=7)

        self.plan["markers"] = table("decision", "feedback")
        s = self.start()
        self.addCleanup(release.set)
        s.algorithm.predict = predict
        s.advance(128)
        self.assertTrue(started.wait(timeout=3))
        s.pause()
        s.resume()
        release.set()
        s.finish()
        self.assertEqual(s.performance.late, 1)
        self.assertEqual(events(s, "late_prediction")[0]["execution"], 1)
        self.assertEqual(events(s, "marker"), [])

    def test_failed_algorithm_preserves_data_and_releases_files(self):
        self.plan["markers"] = table("onset", "trial_end")
        s = self.start()
        with patch.object(s.algorithm, "predict", side_effect=RuntimeError("model failed")):
            s.advance(128)
            self.assertIsInstance(s.pending.exception(timeout=5), RuntimeError)
            with self.assertRaisesRegex(RuntimeError, "model failed"):
                s.advance(150)
        self.assertEqual(s.summary["status"], "failed")
        self.assertFalse(s.summary["attempts"][0]["valid"])
        self.assertTrue(s.record.log.closed)
        self.assertFalse(s.record.file.id.valid)
        with h5py.File(s.directory / "session.h5") as f:
            self.assertEqual(f["metadata"].attrs["status"], "failed")
            np.testing.assert_array_equal(f["raw_signal"][:], s.source.read(0, 150))
        self.assertEqual(events(s)[-1]["error"], "model failed")

    def test_final_write_failure_keeps_raw_signal_and_reports_incomplete(self):
        self.plan.update(algorithm=None, feedback=[])
        s = self.start()
        with patch.object(s.record, "save", side_effect=OSError("cannot write report")):
            with self.assertRaisesRegex(OSError, "cannot write report"):
                s.advance(s.total)
        self.assertEqual(s.summary["status"], "failed")
        self.assertFalse(s.record.file.id.valid)
        with h5py.File(s.directory / "session.h5") as f:
            self.assertEqual(f["metadata"].attrs["status"], "failed")
            np.testing.assert_array_equal(f["raw_signal"][:], s.source.read(0, s.total))

    def test_failed_feedback_is_logged_but_never_marked_as_a_preview(self):
        self.plan["markers"] = table("decision", "feedback", "trial_end")
        s = self.start()

        def failed(decision, directory):
            raise RuntimeError("preview failed")

        s.outputs = [("fixture", failed)]
        s.advance(128)
        s.pending.result(timeout=5)
        with self.assertRaisesRegex(RuntimeError, "preview failed"):
            s.advance(128)
        self.assertEqual([r["name"] for r in events(s, "marker")], ["decision", "trial_end"])
        self.assertEqual(events(s, "feedback")[0]["status"], "failed")
        self.assertEqual(s.summary["feedback"], 0)
        self.assertEqual(s.summary["samples"], 128)

    def test_bounded_history_and_sliced_replay_preserve_complete_signal(self):
        self.plan["source"]["duration_s"] = 70
        self.plan["markers"] = table("decision")
        s = self.start()
        self.complete(s)
        self.assertEqual(s.summary["windows"], 279)
        self.assertEqual(s.summary["feedback"], 279)
        self.assertEqual(len(s.windows), HISTORY_LIMIT)
        self.assertEqual(len(s.feedback_events), HISTORY_LIMIT)
        self.assertEqual(s.trace.shape, (2560, 4))
        self.assertEqual(len(events(s, "prediction")), 279)
        self.assertEqual(len(events(s, "feedback")), 279)
        self.plan["source"] = dict(file=str(s.directory / "session.h5"), trial=1)
        self.plan.update(algorithm=None, feedback=[], markers={})
        replay = self.start()
        with patch.object(replay.source, "read", wraps=replay.source.read) as read:
            replay.advance(70 * 256)
            self.assertTrue(all(stop - start <= 4096 for (start, stop), _ in read.call_args_list))
        self.assertEqual(replay.source_marker_count, 279)
        with h5py.File(replay.directory / "session.h5") as f:
            np.testing.assert_array_equal(f["raw_signal"][:], s.source.read(0, 70*256))
            np.testing.assert_array_equal(f["raw_signal"][-2560:], replay.trace)
