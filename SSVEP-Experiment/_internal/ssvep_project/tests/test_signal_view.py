"""Filtering and zooming change the picture only: not the file, not the session, not the decoder's input."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import h5py
import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.qt_case import QtCase

from bci.app import Console
from bci.display_filter import DisplayFilter, LiveFilter
from bci.plans import DEFAULT_PLAN, SIMULATED_PLAN, read_plan
from bci.session import Session
from bci.signal_view import ALL, SignalView
from bci.storage.history import recordings


def finish(session, after=lambda: None):
    while not session.done:
        if session.pending:
            session.pending.result(timeout=10)
        session.advance(session.next_tick())
        after()
    return session


def power(data, rate, hz):
    t = np.arange(len(data)) / rate
    return abs(np.exp(-2j * np.pi * hz * t) @ data) * 2 / len(data)


def roll(widget, turn, share=.5, control=False):
    area = widget.area()
    place = QPointF(area.left() + share * area.width(), area.center().y())
    QApplication.sendEvent(widget, QWheelEvent(
        place, widget.mapToGlobal(place), QPoint(), QPoint(0, 120 * turn), Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.ControlModifier if control else Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


class FilterTest(QtCase):
    rate = 250

    def setUp(self):
        t = np.arange(8 * self.rate) / self.rate
        self.data = np.column_stack([2000 + np.sin(2 * np.pi * 10 * t) + 5 * np.sin(2 * np.pi * 50 * t) + 4 * np.sin(2 * np.pi * .2 * t)] * 2)

    def test_bands(self):
        middle = slice(2 * self.rate, 6 * self.rate)
        for display in (DisplayFilter(1, 40, True), DisplayFilter(5, 45, True)):
            result = display.zero_phase(self.data, self.rate)[middle, 0]
            self.assertAlmostEqual(power(result, self.rate, 10), 1, delta=.05)
            self.assertLess(power(result, self.rate, 50), .05)
            self.assertLess(abs(result.mean()), .1)
        only = DisplayFilter(None, None, True).zero_phase(self.data, self.rate)[middle, 0]
        self.assertLess(power(only, self.rate, 50), .05)
        self.assertAlmostEqual(only.mean(), self.data[middle, 0].mean(), delta=.1)

    def test_no_filter_and_wrong_bands(self):
        self.assertFalse(DisplayFilter())
        self.assertIs(DisplayFilter().zero_phase(self.data, self.rate), self.data)
        for low, high in ((40, 1), (10, 10), (200, None)):
            with self.assertRaises(ValueError):
                DisplayFilter(low, high).sections(self.rate)
        self.assertIsNone(DisplayFilter(None, 45, True).sections(80))  # nothing to remove at this rate

    def test_live_filter_does_not_depend_on_block_size(self):
        original = self.data.copy()
        display = DisplayFilter(1, 40, True)
        whole = LiveFilter(display, self.rate, self.data[0])(self.data)
        live = LiveFilter(display, self.rate, self.data[0])
        parts = np.concatenate([live(block) for block in np.array_split(self.data, [1, 3, 70, 71, 900])])
        np.testing.assert_allclose(parts, whole, atol=1e-9)
        self.assertLess(np.abs(whole[:50]).max(), 40)  # an offset of 2000 does not ring
        np.testing.assert_array_equal(self.data, original)


class SignalViewTest(QtCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        session = finish(Session(read_plan(DEFAULT_PLAN), cls.root, subject="S01"))
        cls.bytes = (session.directory / "session.h5").read_bytes()
        cls.record = recordings(cls.root)[0]
        cls.row = cls.record.attempts[0]
        with h5py.File(cls.record.h5) as file:
            cls.raw = file["raw_eeg"][:]

    def setUp(self):
        self.record.inspect_signal()
        self.view = SignalView()
        self.view.resize(900, 400)
        self.view.set_channels(self.record.channels)
        self.view.show_execution(self.record, self.row)
        self.view.show()
        self.view.grab()

    def tearDown(self):
        self.view.close()
        self.assertEqual(self.record.h5.read_bytes(), self.bytes)

    def test_raw_values_by_default(self):
        np.testing.assert_array_equal(self.view.plot.values, self.raw[self.row["start"]:self.row["end"], 0])
        self.view.channel.setCurrentIndex(self.view.channel.findData(ALL))
        np.testing.assert_array_equal(self.view.plot.values, self.raw[self.row["start"]:self.row["end"]])

    def test_segment_stays_inside_the_execution(self):
        for left, right in ((-1, 10), (0, self.row["end"] + 1), (10, 10)):
            with self.assertRaises(ValueError):
                self.record.segment(self.row, left, right, [0])
        display = DisplayFilter(5, 45)
        whole = display.zero_phase(self.raw[self.row["start"]:self.row["end"]], self.record.rate)
        at, values = self.record.segment(self.row, 500, 700, [2], display=display)
        self.assertEqual((at[0], at[-1]), (500, 699))
        np.testing.assert_allclose(values[:, 0], whole[500:700, 2], atol=.05 * np.ptp(whole))

    def test_zoom_keeps_the_pointer_in_place(self):
        plot, view = self.view.plot, self.view
        roll(plot, 1, .25)
        width = view.right - view.left
        self.assertLess(width, self.row["end"] - self.row["start"])
        self.assertAlmostEqual(view.left + .25 * width, .25 * self.row["end"], delta=2)
        for _ in range(60):
            roll(plot, 1)
        self.assertEqual(view.right - view.left, 16)
        for _ in range(60):
            roll(plot, -1)
        self.assertEqual((view.left, view.right), (self.row["start"], self.row["end"]))

    def test_drag_keys_and_amplitude(self):
        plot, view = self.view.plot, self.view
        QTest.keyClick(plot, Qt.Key.Key_Plus)
        QTest.keyClick(plot, Qt.Key.Key_Plus)
        left, width = view.left, view.right - view.left
        center = plot.area().center().toPoint()
        QTest.mousePress(plot, Qt.MouseButton.LeftButton, pos=center)
        QTest.mouseMove(plot, center - QPoint(100, 0))
        QTest.mouseRelease(plot, Qt.MouseButton.LeftButton, pos=center - QPoint(100, 0))
        self.assertAlmostEqual(view.left - left, 100 / plot.area().width() * width, delta=2)
        self.assertEqual(view.right - view.left, width)
        for _ in range(30):
            QTest.keyClick(plot, Qt.Key.Key_Right)
        self.assertEqual(view.right, self.row["end"])
        roll(plot, 1, control=True)
        self.assertGreater(plot.gain, 1)
        self.assertEqual(view.right, self.row["end"])
        QTest.mouseDClick(plot, Qt.MouseButton.LeftButton, pos=center)
        self.assertEqual((view.left, view.right, plot.gain), (self.row["start"], self.row["end"], 1))

    def test_choices_carry_over_to_the_next_execution(self):
        view = self.view
        view.channel.setCurrentIndex(view.channel.findData(3))
        view.band.setCurrentIndex(3)
        view.set_channels(self.record.channels)
        view.show_execution(self.record, self.row)
        self.assertEqual((view.index, view.display()), (3, DisplayFilter(8, 30)))

    def test_custom_band_and_errors(self):
        view = self.view
        view.band.setCurrentIndex(view.band.count() - 1)
        self.assertTrue(view.low.isVisible())
        view.low.setValue(50)
        self.assertIn("下限应低于上限", view.plot.empty)
        view.grab()
        view.low.setValue(4)
        self.assertTrue(len(view.plot.traces))
        self.assertIn("不改变保存的数据", view.band.toolTip())


class LiveDisplayTest(QtCase):
    def run_plan(self, plan, root, change):
        ui = Console(read_plan(plan), root, headless=True, fast=True)
        self.addCleanup(ui.close)
        ui.resize(1280, 800)
        ui.show()
        change(ui)
        ui.start("trial", ui.current_plan())
        finish(ui.session, after=ui.wave.grab)
        return ui

    def test_live_filter_leaves_session_and_decoder_alone(self):
        with TemporaryDirectory() as folder:
            results = []
            for name, change in (("raw", lambda ui: None),
                                 ("filtered", lambda ui: ui.live_display.set(filter=DisplayFilter(5, 45, True), seconds=2, gain=4))):
                ui = self.run_plan(DEFAULT_PLAN, Path(folder) / name, change)
                s = ui.session
                with h5py.File(s.directory / "session.h5") as file:
                    results.append((file["raw_eeg"][:], [(a["decision"], a["windows"]) for a in s.attempts], s.trace.copy()))
                self.assertEqual(ui.wave.live is not None, name == "filtered")
                if name == "filtered":
                    self.assertFalse(np.allclose(ui.wave.live_trace, s.trace))
                    self.assertEqual(len(ui.wave.live_trace), len(s.trace))
                    ui.wave.live = None  # filtering in blocks gives the same picture as filtering at once
                    blocks = ui.wave.live_trace
                    np.testing.assert_allclose(ui.wave.filtered(s)[-200:], blocks[-200:], atol=.05 * np.ptp(blocks))
                ui.close()
            for a, b in zip(*results):
                np.testing.assert_array_equal(a, b)

    def test_band_outside_the_sampling_rate_only_shows_a_message(self):
        with TemporaryDirectory() as folder:
            ui = self.run_plan(DEFAULT_PLAN, Path(folder), lambda ui: ui.live_display.set(filter=DisplayFilter(200, None)))
            self.assertEqual(ui.session.summary["status"], "complete")
            self.assertEqual(ui.live_display.text(), "200～∞ Hz")
            self.assertIsNone(ui.wave.live)
            ui.close()

    def test_both_pages_share_the_choice(self):
        with TemporaryDirectory() as folder:
            ui = Console(read_plan(SIMULATED_PLAN), Path(folder), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.assertIs(ui.run_view.wave.display, ui.wave.display)
            control = next(b for b in ui.run_view.findChildren(type(ui.button)) if b.text() == "显示")
            action = next(a for a in control.menu().actions() if "8～30" in a.text())
            action.trigger()
            self.assertEqual(ui.live_display.filter, DisplayFilter(8, 30))
            self.assertIn("8～30 Hz", control.text())  # a filtered picture always says so
            self.assertTrue(action.isChecked())
            ui.close()
