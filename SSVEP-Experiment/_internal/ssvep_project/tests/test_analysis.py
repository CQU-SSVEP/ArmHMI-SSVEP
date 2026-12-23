"""Statistics of saved recordings. They only read, and running an algorithm again repeats the experiment exactly."""
from copy import deepcopy
import csv
from dataclasses import replace
from math import log2
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import h5py
import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QMessageBox

from tests.qt_case import QtCase

from bci import analysis
from bci.app import Console
from bci.display_filter import DisplayFilter
from bci.history import History
from bci.modules import Registry
from bci.plans import DIRECTIONS_PLAN, SAMPLES, SIMULATED_PLAN, read_plan
from bci.session import Session
from bci.stimuli import outcome
from bci.storage.history import recordings

SOURCES = {9.25: "01", 11.25: "02", 13.25: "03", 10.75: "10"}


def finish(session, stop=None):
    while not session.done:
        if session.pending:
            session.pending.result(timeout=10)
        session.advance(session.next_tick())
        if stop and len(session.attempts) >= stop:
            session.finish()
    return session.directory


def directions(trials, window=2., threshold=.4, confirmations=3):
    plan = deepcopy(read_plan(DIRECTIONS_PLAN))
    plan.update(name="四方向", window_s=window, step_s=.25)
    plan["trials"] = [{"file": str(SAMPLES / f"target_{n}_{hz:g}Hz.mat"), "trial": t} for t in trials for hz, n in SOURCES.items()]
    plan["algorithm"] = {"id": "fbscca", "config": {"threshold": threshold, "confirmations": confirmations}}
    plan["paradigm"]["config"].update(cue_s=0, rest_s=0)
    return plan


def files(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def wait(ms):
    """A real event loop. QTest.qWait keeps the interpreter lock, so worker threads would stand still."""
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


class AnalysisTest(QtCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name) / "runs"
        cls.root.mkdir()
        # The high threshold leaves some trials of the second participant without a decision.
        cls.first = finish(Session(directions((1, 2)), cls.root, subject="S01"))
        cls.second = finish(Session(directions((11, 12, 13), threshold=.55, confirmations=2), cls.root, subject="S02"))
        cls.partial = finish(Session(directions((1,)), cls.root, subject="S03"), stop=2)
        cls.test_run = finish(Session(directions((1,)), cls.root, purpose="trial"))
        cls.before = files(cls.root)
        cls.registry = Registry()

    def record(self, directory):
        return next(r for r in recordings(self.root) if r.directory == directory)

    def tearDown(self):
        self.assertEqual(files(self.root), self.before)  # nothing here may change a recording

    def test_outcomes(self):
        self.assertEqual(outcome(dict(target_hz=9.25, target="左", decision=9.25)), "correct")
        self.assertEqual(outcome(dict(target_hz=9.25, target="左", decision=11.25)), "wrong")
        self.assertEqual(outcome(dict(target_hz=9.25, target="左", decision=None)), "none")
        self.assertIsNone(outcome(dict(target_hz=None, target=None, decision=None)))

    def test_transfer_rate(self):
        self.assertAlmostEqual(analysis.itr(4, 1, 2), 60)  # two bits every two seconds
        p = .9
        bits = 2 + p * log2(p) + .1 * log2(.1 / 3)
        self.assertAlmostEqual(analysis.itr(4, p, 3), bits * 20)
        for count, accuracy, seconds in ((4, .25, 1), (4, .1, 1), (1, 1, 1), (4, 1, None)):
            self.assertEqual(analysis.itr(count, accuracy, seconds), 0)

    def test_summary_counts_undecided_trials(self):
        record = self.record(self.second)
        items = analysis.trials(record, self.registry)
        summary = analysis.summarize(items)
        saved = [(a["target_hz"], a["decision"]) for a in record.attempts]
        self.assertEqual(summary.trials, 12)
        self.assertEqual(summary.correct, sum(a == b for a, b in saved))
        self.assertEqual(summary.undecided, sum(b is None for _, b in saved))
        self.assertGreater(summary.undecided, 0)
        self.assertEqual(summary.correct + summary.wrong + summary.undecided, 12)
        self.assertAlmostEqual(summary.accuracy, summary.correct / 12)
        rate = record.snapshot["signal"]["rate"]
        for t in items:
            full = (t.row["end"] - t.row["start"] - t.row["onset"]) / rate
            if t.outcome == "none":
                self.assertAlmostEqual(t.seconds, full)  # an unanswered trial took all of its time
            else:
                windows = t.row["windows"]
                self.assertAlmostEqual(t.seconds, 2 + (windows - 1) * .25)

    def test_confusion_and_participants(self):
        items = [t for d in (self.first, self.second) for t in analysis.trials(self.record(d), self.registry)]
        rows, columns, counts = analysis.confusion(items)
        self.assertEqual(len(rows), 4)
        self.assertEqual(columns, [*rows, analysis.UNDECIDED])
        self.assertEqual(counts.sum(axis=1).tolist(), [5] * 4)
        summary = analysis.summarize(items)
        self.assertEqual(np.trace(counts), summary.correct)
        self.assertEqual(counts[:, -1].sum(), summary.undecided)
        self.assertEqual({k: len(v) for k, v in analysis.by_subject(items).items()}, {"S01": 8, "S02": 12})

    def test_same_settings_repeat_the_experiment(self):
        for directory in (self.first, self.second):
            record = self.record(directory)
            plan = record.plan
            rows, ends = analysis.decode(record, plan["algorithm"], plan["window_s"], plan["step_s"], self.registry)
            for key in ("decision", "windows"):
                self.assertEqual([r[key] for r in rows], [r[key] for r in record.attempts])
            self.assertEqual(ends, analysis.decision_ends(record))

    def test_algorithm_gets_raw_windows_and_no_target(self):
        record = self.record(self.first)
        with h5py.File(record.h5) as file:
            raw = file["raw_eeg"][:]
        seen, infos = [], []

        class Spy:
            def predict(self, *args, **kwargs):
                self.assert_plain(args, kwargs)
                return SimpleNamespace(decision=None)

            @staticmethod
            def assert_plain(args, kwargs):
                seen.append((args, kwargs))

        def create(kind, entry, info):
            if kind == "algorithms":
                infos.append((entry, info))
                return Spy()
            return Registry.create(self.registry, kind, entry, info)

        with patch.object(self.registry, "create", create):
            rows, ends = analysis.decode(record, {"id": "fbscca"}, 1., .5, self.registry)
        self.assertEqual((ends, {r["decision"] for r in rows}), ({}, {None}))
        self.assertNotIn("target", repr(infos))
        rate, i = 256, 0
        for row in record.attempts:
            end = row["start"] + row["onset"] + rate
            while end <= row["end"]:
                (window,), extra = seen[i]
                self.assertEqual(extra, {})
                np.testing.assert_array_equal(window, raw[end - rate:end])
                end, i = end + rate // 2, i + 1
        self.assertEqual(i, len(seen))

    def test_decoding_a_recording_without_a_classifier_is_scored(self):
        record = self.record(self.first)
        record.plan = dict(record.plan, algorithm=None)
        self.assertIsNone(analysis.summarize(analysis.trials(record, self.registry)).accuracy)
        rows, ends = analysis.decode(record, {"id": "scca"}, 2., .25, self.registry)
        self.assertIsNotNone(analysis.summarize(analysis.trials(record, self.registry, rows, ends)).accuracy)

    def test_too_long_window(self):
        with self.assertRaisesRegex(ValueError, "超过了试次长度"):
            analysis.decode(self.record(self.first), {"id": "fbscca"}, 30., .25, self.registry)

    def test_spectrum_finds_a_known_line(self):
        """10 Hz with amplitude 3 in one channel, noise in both. Averaging keeps the locked line."""
        rate, rng = 200, np.random.default_rng(1)
        with TemporaryDirectory() as folder:
            path = Path(folder) / "raw.h5"
            t = np.arange(4 * rate) / rate
            data = rng.normal(0, 1, (6, 4 * rate, 2))
            data[:, :, 0] += 3 * np.sin(2 * np.pi * 10 * t) + 500
            with h5py.File(path, "w") as file:
                file["raw_eeg"] = data.reshape(-1, 2)
            record = SimpleNamespace(h5=path, subject="S", directory=folder, snapshot={
                "signal": dict(rate=rate, channels=["A", "B"], unit="µV", frequencies=[10.])})
            items = [SimpleNamespace(record=record, row=dict(start=i * 800, end=i * 800 + 800, onset=0, execution=i + 1)) for i in range(6)]
            for average in (False, True):
                s = analysis.spectrum(items, 10., average)
                peak = np.argmax(s.amplitude(0))
                self.assertAlmostEqual(s.frequencies[peak], 10, delta=.1)
                self.assertAlmostEqual(s.amplitude(0)[peak], 3, delta=.15)
                self.assertEqual([f for f, _ in s.lines], [10, 20, 30])
                self.assertGreater(s.lines[0][1][0], 20)  # dB in the channel with the line
                self.assertLess(abs(s.lines[1][1][0]), 12)
            items[1].row["end"] -= 700
            with self.assertRaisesRegex(ValueError, "不足 1 秒"):
                analysis.spectrum(items, 10.)

    def test_run_page_counts_undecided_trials(self):
        """The score at the end of a run is the one the statistics show later."""
        with TemporaryDirectory() as folder:
            ui = Console(directions((1,), threshold=.99), Path(folder), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.start("experiment", ui.current_plan(), subject="S01")
            finish(ui.session)
            ui.run_view.finish(ui.session.summary)
            self.assertEqual(ui.run_view.score.text(), "识别正确 0 / 4")
            ui.close()

    def test_replayed_targets_keep_their_names(self):
        """A recording replayed without a stimulus list still puts correct trials on the diagonal."""
        source = self.record(self.first)
        draft = source.replay_plan(source.attempts[0], signal_only=True)
        draft.update({key: source.plan[key] for key in ("algorithm", "window_s", "step_s")})
        with TemporaryDirectory() as folder:
            finish(Session(draft, Path(folder)))
            items = analysis.trials(recordings(Path(folder))[0], self.registry)
            rows, columns, counts = analysis.confusion(items)
        self.assertEqual((items[0].outcome, rows, columns, counts.tolist()), ("correct", [items[0].target], rows, [[1]]))

    def test_long_trials_are_shortened(self):
        items = analysis.trials(self.record(self.first), self.registry)
        full = analysis.spectrum(items, 9.25)
        self.assertFalse(full.shortened)
        with patch.object(analysis, "SEGMENT_LIMIT", 300 * len(full.channels)):
            part = analysis.spectrum(items, 9.25)
        self.assertTrue(part.shortened)
        self.assertAlmostEqual(part.seconds, 300 / analysis.signal_info(items[0].record).rate)

    def test_decoding_holds_one_instance_at_a_time(self):
        record, held, most = self.record(self.first), [], []

        class Once:
            def __init__(self):
                held.append(self)
                most.append(len(held))

            def predict(self, window):
                return SimpleNamespace(decision=None)

            def close(self):
                held.remove(self)

        real = self.registry.create
        with patch.object(self.registry, "create", lambda kind, entry, info:
                          Once() if kind == "algorithms" else real(kind, entry, info)):
            analysis.decode(record, {"id": "fbscca"}, 2., .25, self.registry)
        self.assertEqual((len(most), max(most), held), (8, 1, []))

    # The page

    def test_page_keeps_the_exact_settings(self):
        """Small steps and settings that a module does not declare are decoded as in the experiment."""
        plan = directions((1,), window=2.125)
        plan["step_s"] = .125
        plan["algorithm"]["config"]["private"] = "kept"
        with TemporaryDirectory() as folder:
            finish(Session(plan, Path(folder), subject="S01"))
            ui = Console(read_plan(SIMULATED_PLAN), Path(folder), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.open_analysis()
            page = ui.analysis
            page.tabs[3].click()
            self.assertEqual((page.window_s.value(), page.step_s.value()), (2.125, .125))
            self.assertEqual((page.window_s.text(), page.step_s.text()), ("2.125 s", "0.125 s"))
            with patch("bci.analysis.decode", side_effect=RuntimeError) as run:
                page.run_button.click()
                self.finish_decoding(page)
            self.assertEqual((run.call_args.args[1]["config"], run.call_args.args[2:4]),
                             ({"threshold": .4, "confirmations": 3, "private": "kept"}, (2.125, .125)))
            ui.close()

    def test_electrode_is_found_by_name(self):
        _, page = self.page()
        page.tabs[1].click()
        names = page.spectrum.channels
        page.electrode.setCurrentIndex(page.electrode.findText(names[-1]))
        shown = page.curve.y.copy()
        page.spectrum = replace(page.spectrum, channels=names[::-1], power=page.spectrum.power[:, ::-1])
        page.draw_spectrum()
        np.testing.assert_array_equal(page.curve.y, shown)
        page.spectrum = replace(page.spectrum, channels=names[:2], power=page.spectrum.power[:, :2])
        page.draw_spectrum()
        self.assertIn(names[-1], page.curve.empty)

    def page(self):
        ui = Console(read_plan(SIMULATED_PLAN), self.root, headless=True, fast=True)
        self.addCleanup(ui.close)
        ui.resize(1280, 800)
        ui.show()
        ui.open_analysis()
        return ui, ui.analysis

    def finish_decoding(self, page):
        limit = monotonic() + 30
        while page.busy and monotonic() < limit:
            wait(20)
        self.assertFalse(page.busy)

    def test_page_starts_with_complete_experiments(self):
        ui, page = self.page()
        self.assertEqual(ui.windowTitle(), "数据分析 - 脑机实验平台")
        self.assertEqual({r.subject for r in page.checked}, {"S01", "S02"})  # no trial run, no unfinished run
        self.assertEqual(page.facts["trials"].text(), "20")
        self.assertEqual(page.people.rowCount(), 2)
        self.assertTrue(ui.csv_button.isEnabled())
        page.check_all(False)
        self.assertEqual(page.facts["accuracy"].text(), "—")
        self.assertFalse(ui.csv_button.isEnabled())
        page.check_all(True)
        self.assertEqual(page.facts["trials"].text(), str(20 + 4 + len(analysis.valid_rows(self.record(self.partial)))))
        ui.go_home()
        self.assertEqual(ui.page, "home")

    def test_page_opens_the_run_chosen_in_the_records(self):
        ui, _ = self.page()
        ui.go_home()
        browser = History(self.root, ui, selected=self.partial)
        browser.analyse.click()
        self.assertEqual(ui.page, "analysis")
        self.assertIn(self.partial, [r.directory for r in ui.analysis.checked])
        self.assertEqual(ui.analysis.wave_record.directory, self.partial)

    def test_page_decodes_again_and_exports(self):
        ui, page = self.page()
        page.tabs[3].click()
        self.assertFalse(ui.csv_button.isEnabled())
        self.assertEqual(page.algorithm.currentData(), "fbscca")
        page.algorithm.setCurrentIndex(page.algorithm.findData("scca"))
        page.window_s.setValue(1.5)
        page.run_button.click()
        self.assertTrue(page.busy)
        self.assertFalse(page.sessions.isEnabled())
        self.finish_decoding(page)
        self.assertEqual((page.failures, len(page.results)), ([], 2))
        self.assertEqual(page.comparison.rowCount(), 3)
        self.assertNotIn("—", [page.comparison.item(i, 3).text() for i in range(3)])
        with TemporaryDirectory() as folder, patch("bci.analysis_view.QFileDialog.getExistingDirectory", return_value=folder):
            ui.export_csv()
            for tab in (0, 1):
                page.tabs[tab].click()
                ui.export_csv()
            names = sorted(p.name for p in Path(folder).iterdir())
            self.assertEqual(names, sorted(f"四方向-{n}.csv" for n in ("试次", "汇总", "频谱", "重新解码-试次", "重新解码-汇总")))
            text = (Path(folder) / "四方向-试次.csv").read_bytes()
            self.assertTrue(text.startswith(b"\xef\xbb\xbf"))  # Excel reads the headers as UTF-8
            rows = list(csv.DictReader(text.decode("utf-8-sig").splitlines()))
            self.assertEqual(len(rows), 20)
            self.assertEqual({r["被试"] for r in rows}, {"S01", "S02"})
            with patch("bci.analysis_view.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
                self.assertEqual(page.export(), [])  # an existing file is only replaced after asking

    def test_stop_and_module_failure(self):
        _, page = self.page()
        page.tabs[3].click()
        page.run_button.click()
        page.run_button.click()  # now a stop button
        self.finish_decoding(page)
        self.assertLess(len(page.results), 2)
        with patch("bci.analysis.decode", side_effect=RuntimeError("模块出错")):
            page.run_button.click()
            self.finish_decoding(page)
        self.assertIn("模块出错", page.decode_note.text())
        page.run_button.click()
        page.pick_plan()  # another choice ends the work in progress
        self.assertFalse(page.busy)
        self.assertTrue(page.sessions.isEnabled())

    def test_page_without_recordings(self):
        with TemporaryDirectory() as folder:
            ui = Console(read_plan(SIMULATED_PLAN), Path(folder), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.open_analysis()
            for tab in ui.analysis.tabs:
                tab.click()
                self.assertFalse(ui.csv_button.isEnabled())

    def test_channel_outputs_have_no_accuracy(self):
        with TemporaryDirectory() as folder:
            finish(Session(read_plan(SIMULATED_PLAN), Path(folder), subject="S01"))
            ui = Console(read_plan(SIMULATED_PLAN), Path(folder), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.open_analysis()
            page = ui.analysis
            self.assertEqual(page.scored.currentIndex(), 1)
            page.tabs[1].click()
            self.assertIsNotNone(page.spectrum)
            page.tabs[3].click()
            self.assertFalse(page.run_button.isEnabled())
            ui.close()

    def test_display_filter_in_the_page_reads_only(self):
        """The filtered picture differs, and decoding afterwards still repeats the experiment."""
        _, page = self.page()
        page.tabs[2].click()
        raw = page.view.plot.traces.copy()
        page.view.band.setCurrentIndex(2)
        page.view.notch.setChecked(True)
        self.assertEqual(page.view.display(), DisplayFilter(5, 45, True))
        self.assertFalse(np.allclose(raw, page.view.plot.traces))
        page.tabs[3].click()
        page.run_button.click()
        self.finish_decoding(page)
        for directory, (rows, _) in page.results.items():
            record = self.record(directory)
            settings = page.shown[0].plan["algorithm"]["config"]
            if record.plan["algorithm"]["config"] == settings:
                self.assertEqual([r["decision"] for r in rows], [r["decision"] for r in record.attempts])
        self.assertEqual(page.sessions.item(0, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable, Qt.ItemFlag.ItemIsUserCheckable)
