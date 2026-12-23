"""Read-only session history, execution selection and explicit offline replay."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import h5py
import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from tests.qt_case import QtCase

from bci.app import Console
from bci.history import History
from bci.plans import SIMULATED_PLAN, read_plan
from bci.session import Session, preflight
from bci.storage.history import EventLog, Recording, recordings


def finish(session):
    try:
        while not session.done:
            if session.pending:
                session.pending.result(timeout=5)
            session.advance(session.next_tick())
    finally:
        if not session.done:
            session.finish()
    return session.directory


def files(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}


class HistoryTest(QtCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.sim = read_plan(SIMULATED_PLAN)

    def test_find_old_renamed_and_incomplete_sessions(self):
        (self.root / "plans").mkdir()
        browser = History(self.root)
        self.assertFalse(browser.review.isEnabled())
        s = Session(self.sim, self.root, subject="Test-01")
        s.advance(32)
        s.finish()
        path = s.directory / "snapshot.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["started_at"]  # v0.7 used the directory name
        path.write_text(json.dumps(data), encoding="utf-8")
        new = finish(Session(self.sim, self.root, subject="Test-02"))
        renamed = new.rename(self.root / "renamed")
        bad = self.root / "incomplete"
        bad.mkdir()
        (bad / "summary.json").write_text("{", encoding="utf-8")
        self.assertEqual(len(recordings(renamed)), 1)
        self.assertTrue(recordings(renamed)[0].date)
        browser.refresh()
        self.assertEqual(browser.sessions.rowCount(), 3)
        browser.query.setText("test-01 CHANNEL_RMS " + s.directory.name[:4])
        self.assertEqual([r.directory for r in browser.visible], [s.directory])
        browser.state.setCurrentIndex(browser.state.findData("complete"))
        self.assertFalse(browser.review.isEnabled())
        browser.query.clear()
        browser.review.click()
        self.assertEqual(browser.events.rowCount(), 23)
        browser.pages.setCurrentIndex(0)
        browser.state.setCurrentIndex(browser.state.findData("incomplete"))
        browser.review.click()
        self.assertFalse(browser.raw.isEnabled())
        self.assertEqual(browser.events.rowCount(), 0)
        self.assertIn("summary.json", browser.message.text())

    def test_review_and_replay_third_execution_without_changing_original(self):
        plan = read_plan()
        plan["markers"] = {"onset": dict(code=5, label="开始")}
        s = Session(plan, self.root, subject="Demo")
        s.advance(s.cue + 111)
        s.pause()
        s.resume()
        s.advance(s.cue + 320)
        s.mark_invalid()
        s.redo()
        directory = finish(s)
        before = files(directory)
        ui = Console(self.sim, self.root, headless=True, fast=True)
        self.assertTrue(ui.history_action.isEnabled())
        browser = History(self.root, ui, selected=directory)
        self.assertEqual(browser.attempts.rowCount(), 3)
        self.assertIn("中断", browser.attempts.item(0, 4).text())
        self.assertTrue(browser.raw.isEnabled())
        self.assertFalse(browser.replay.isEnabled())
        self.assertIn("无效", browser.attempts.item(1, 4).text())
        browser.attempts.setCurrentCell(2, 0)
        browser.events.setCurrentCell(2, 0)
        self.assertEqual(browser.events.item(2, 1).text(), "[597, 1109)")
        with h5py.File(directory / "session.h5", "r") as h5:
            np.testing.assert_array_equal(browser.plot.values, h5["raw_signal"][597:1109, 0])
        browser.category.setCurrentIndex(browser.category.findData("markers"))
        self.assertEqual(browser.items[0]["sample"], 469)
        self.assertEqual((browser.plot.cursor, browser.plot.start), (469, 431))
        browser.category.setCurrentIndex(browser.category.findData("feedback"))
        self.assertEqual(browser.events.rowCount(), 2)
        self.assertEqual(browser.events.item(0, 2).text(), "1109")
        with patch.object(ui, "discard_ok", return_value=False):
            browser.replay.click()
        self.assertIsNone(browser.draft)
        browser.replay.click()
        self.assertEqual(ui.current_plan()["source"]["trial"], 3)
        self.assertEqual((ui.page, ui.plan_path), ("plan", None))
        self.assertTrue(ui.dirty)
        self.assertIsNone(ui.session)
        self.assertEqual(len(recordings(self.root)), 1)
        again = finish(Session(ui.current_plan(), self.root))
        self.assertNotEqual(again, directory)
        replay = Recording(again)
        self.assertEqual(replay.summary["decision"], 13.25)
        self.assertEqual(replay.summary["windows"], 3)
        self.assertEqual(replay.summary["source_markers"], 1)
        self.assertEqual(replay.summary["markers"], 1)
        log = EventLog(again)
        source, current = log.read(log.offsets[1, "markers"])
        self.assertEqual((source["source_execution"], source["sample"], current["sample"]), (3, 38, 38))
        self.assertEqual(files(directory), before)

    def test_paging_and_vector_trend_include_last_window(self):
        self.sim["source"]["duration_s"] = 35
        path = finish(Session(self.sim, self.root))
        browser = History(path, selected=path)
        self.assertEqual(browser.events.rowCount(), 100)
        browser.pager.setValue(2)
        self.assertEqual(browser.events.rowCount(), 39)
        browser.events.setCurrentCell(38, 0)
        self.assertEqual(browser.events.item(38, 0).text(), "139")
        browser.channel.setCurrentIndex(browser.channel.findData(-4))
        self.assertEqual(len(browser.plot.values), 139)
        self.assertEqual(browser.plot.values[-1], browser.items[-1]["value"][3])
        self.assertEqual(browser.plot.cursor, 1)
        browser.overview()
        self.assertLessEqual(len(browser.plot.values), 2400)
        self.assertEqual(browser.events.currentRow(), -1)
        self.assertIn("[0, 8960)", browser.view.interval.text())

    def test_unknown_algorithm_still_allows_signal_only_replay(self):
        path = finish(Session(self.sim, self.root))
        snapshot = path / "snapshot.json"
        data = json.loads(snapshot.read_text(encoding="utf-8"))
        data["plan"]["algorithm"]["id"] = "not_installed"
        snapshot.write_text(json.dumps(data), encoding="utf-8")
        ui = Console(self.sim, self.root, headless=True, fast=True)
        with patch.object(ui.registry, "create", side_effect=AssertionError("unexpected module execution")):
            browser = History(path, ui, selected=path)
            self.assertEqual(browser.events.rowCount(), 23)
            with patch("bci.history.QMessageBox.warning") as warn:
                browser.replay.click()
                warn.assert_called_once()
            self.assertIsNone(browser.draft)
            browser.raw.click()
        self.assertIsNone(ui.current_plan()["algorithm"])
        self.assertFalse(ui.current_plan()["feedback"])
        self.assertEqual(Recording(finish(Session(ui.current_plan(), self.root))).summary["samples"], 1536)

    def test_mismatched_boundaries_and_truncated_log(self):
        path = finish(Session(self.sim, self.root))
        summary = path / "summary.json"
        data = json.loads(summary.read_text(encoding="utf-8"))
        data["attempts"][0]["end"] -= 1
        summary.write_text(json.dumps(data), encoding="utf-8")
        with (path / "events.jsonl").open("ab") as file:
            file.write(b'{"event":')
        browser = History(path, selected=path)
        self.assertIn("执行区间", browser.message.text())
        self.assertEqual(browser.log.bad_lines, 1)
        self.assertEqual(browser.events.rowCount(), 23)
        self.assertFalse(browser.replay.isEnabled())
        self.assertFalse(browser.raw.isEnabled())
        with self.assertRaises(ValueError):
            browser.record.replay_plan(browser.row)

    def test_module_versions_checked_after_loading_recording(self):
        path = finish(Session(self.sim, self.root))
        record = Recording(path)
        record.snapshot["provenance"]["modules"]["algorithms/channel_rms"] = "0.1"
        draft = record.replay_plan(record.attempts[0])
        report = preflight(draft)
        self.assertEqual(len(report["warnings"]), 1)
        self.assertIn("channel_rms", report["warnings"][0])
