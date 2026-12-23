"""No visible window, audio, settings, devices or network in these tests."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import h5py
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtTest import QTest
from tests.qt_case import QtCase
from PySide6.QtWidgets import QApplication

from bci.app import Console
from bci.device_ui import DeviceSettings
from bci.plan_editor import ComponentEditor
from bci.plans import PRESENTATION_PLAN, read_plan, save_plan, validate
from bci.stimuli import Stimulus
from bci.drawing import luminance, write
from bci.presentation import Participant, check_refresh
from bci.session import Session


class PresentationTests(QtCase):

    def test_rotated_text_is_drawn(self):
        def dark(scale, angle):
            image = QImage(200, 200, QImage.Format.Format_RGB32)
            image.fill(QColor("white"))
            p = QPainter(image)
            p.translate(100, 100)
            p.scale(scale, scale)
            p.rotate(angle)
            write(p, QRectF(-90, -90, 180, 180), "ABC", 30, "black")
            p.end()
            return any(QColor(image.pixel(x, y)).lightness() < 128 for x in range(0, 200) for y in range(0, 200))

        for angle in (0, 90, 180, 270):
            self.assertTrue(dark(1, angle), angle)
        self.assertFalse(dark(.15, 0))  # too small to read

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = read_plan(PRESENTATION_PLAN)
        self.cfg = self.plan["paradigm"]["config"]

    def start(self):
        ui = Console(self.plan, self.root, headless=True, fast=True)
        self.addCleanup(ui.close)
        ui.start_experiment(flicker=True)  # headless must still force static previews
        self.assertEqual(ui.page, "run")
        self.assertFalse(ui.participant.flicker)
        return ui

    def until(self, ui, condition):
        for _ in range(300):
            if condition():
                return
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        self.fail((ui.session.phase, ui.session.clock, ui.state.text()))

    def test_steps_editor_round_trip_and_isolation(self):
        original = deepcopy(self.cfg)
        editor = ComponentEditor(self.cfg)
        editor.insert({"kind": "text", "text": "准备", "seconds": 2})
        editor.move(-1)
        editor.apply()
        self.assertEqual(self.cfg, original)
        steps = editor.config["before"]
        self.assertEqual(len(steps), len(original["before"]) + 1)
        self.assertEqual(steps[-2], dict(kind="text", seconds=2, text="准备"))
        ui = Console(self.plan, self.root, headless=True, fast=True)
        self.addCleanup(ui.close)

        def add_fixation(dialog):
            dialog.insert({"kind": "fixation", "seconds": .5})
            dialog.apply()
            return dialog.result()

        with patch.object(ComponentEditor, "exec", add_fixation):
            ui.edit_steps()
        for key, text in (("columns", "3"), ("contrast", "0.3"), ("phase_step_deg", "90"), ("rating_every", "2")):
            field = ui.fields["paradigms", "ssvep_selection", key]
            field.control.setText(text)
            field.control.editingFinished.emit()
        self.assertTrue(ui.dirty)
        self.assertEqual(ui.steps.text(), f"{len(original['before']) + 1} 步")
        path = self.root / "test.json"
        save_plan(ui.current_plan(), path)
        saved = read_plan(path)["paradigm"]["config"]
        self.assertEqual(saved["before"][-1], dict(kind="fixation", seconds=.5))
        self.assertEqual((saved["columns"], saved["contrast"], saved["phase_step_deg"], saved["rating_every"]),
                         (3, .3, 90, 2))
        self.assertNotIn("flicker", saved)

    def test_invalid_options(self):
        for key, value in [("contrast", 1.2), ("rating_s", -1), ("rating_every", .5),
                           ("before", [{"kind": "bad"}]), ("columns", 0), ("phase_step_deg", 361),
                           ("before", [{"kind": "tone", "seconds": .1}])]:
            original = self.cfg.copy()
            self.cfg[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(self.plan)
            self.cfg.clear()
            self.cfg.update(original)

    def test_steps_and_group_rating_do_not_pad_eeg(self):
        self.plan.update(algorithm=None, feedback=[])
        self.cfg.update(rating_every=2, rest_s=0)
        s = Session(self.plan, self.root)
        self.addCleanup(s.finish)
        for t, name in [(0, "text"), (384, "fixation"), (576, "tone")]:
            s.advance(t)
            self.assertEqual(s.component.kind, name)
            self.assertEqual(s.position, 0)
        s.advance(640)
        self.assertEqual(s.phase, "cue")
        s.advance(896)
        self.assertEqual((s.phase, s.position), ("running", 0))
        s.advance(s.cue+s.total)
        self.assertEqual(s.index, 1)
        self.assertNotIn("fatigue", s.attempts[0])
        s.advance(s.cue+s.total)
        self.assertEqual(s.phase, "rating")
        with self.assertRaises(ValueError):
            s.rate_fatigue(6)
        s.rate_fatigue(4)
        s.rate_fatigue(2)
        s.advance(s.clock)
        self.assertEqual(s.attempts[1]["fatigue"], 4)
        s.advance(s.cue+s.total)
        self.assertEqual(s.phase, "rating")
        s.advance(s.rating_end)
        self.assertTrue(s.done)
        self.assertIsNone(s.attempts[2]["fatigue"])
        with h5py.File(s.directory / "session.h5") as f:
            self.assertEqual(json.loads(f["attempts"][1])["fatigue"], 4)
            np.testing.assert_array_equal(f["raw_eeg"][:], np.concatenate([r.samples for r in s.trials]))

    def test_keyboard_mouse_timeout_and_predictions(self):
        ui = self.start()
        s, view = ui.session, ui.participant
        self.assertEqual(view.scene, "text")
        self.until(ui, lambda: s.phase == "cue")
        self.assertEqual((view.scene, view.stimuli[view.target].hz), ("cue", 13.25))
        self.until(ui, lambda: view.scene == "stimulus")
        self.assertIsNone(view.detail)
        self.until(ui, lambda: view.scene == "feedback")
        self.assertEqual(view.stimuli[view.detail].hz, 13.25)
        self.until(ui, lambda: s.phase == "rating")
        QTest.keyClick(view, Qt.Key.Key_2)
        self.assertEqual(s.phase, "rest")
        self.until(ui, lambda: s.phase == "rating")
        fourth = list(view.choices())[3].center().toPoint()
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=fourth)
        self.until(ui, lambda: s.done)
        self.assertEqual([a["fatigue"] for a in s.attempts], [2, 4, None])
        self.assertEqual([a["decision"] for a in s.attempts], [13.25, 9.75, 13.75])
        self.assertFalse(view.isVisible())
        self.assertEqual(s.summary["windows"], 9)
        for name in ("prompt.wav", "cue.wav", "subject-running.png", "subject-rating.png"):
            self.assertTrue((s.directory / name).is_file())
        logs = [json.loads(t) for t in (s.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([e["status"] for e in logs if e["event"] == "rating"],
                         ["answered", "answered", "timeout"])
        report = json.loads((s.directory / "presentation.json").read_text())
        self.assertFalse(report["flicker"])
        self.assertEqual(report["draw_count"], 0)

    def test_esc_redoes_a_trial_and_a_pause_after_its_signal_moves_on(self):
        self.plan.update(algorithm=None, feedback=[])
        ui = self.start()
        s, view = ui.session, ui.participant
        QTest.keyClick(view, Qt.Key.Key_Escape)
        self.assertTrue(s.paused)
        self.assertFalse(view.isVisible())
        self.assertFalse(view.frame_timer.isActive())
        self.assertIn("重做", ui.run_view.phase.text())
        ui.pause_button.click()
        self.assertEqual((s.index, s.attempt), (0, 2))
        self.until(ui, lambda: s.phase == "rating")
        view.close()
        self.assertTrue(s.paused)
        self.assertIn("下一个试次", ui.run_view.phase.text())
        ui.pause_button.click()
        self.assertEqual((s.index, s.phase), (1, "component"))
        self.assertEqual([r["status"] for r in s.attempts], ["interrupted", "complete"])
        self.assertEqual([r["end"] for r in s.attempts], [0, 1114])
        self.assertIsNone(s.attempts[1]["fatigue"])
        ui.abort_button.click()
        self.assertFalse(view.isVisible())
        self.assertEqual(s.summary["valid_trials"], 1)
        self.assertTrue(ui.back_button.isVisibleTo(ui))
        self.assertTrue(ui.next_button.isVisibleTo(ui))
        self.assertIn("中止", ui.run_view.position.text())

    def test_only_actual_feedback_is_displayed(self):
        self.plan["feedback"] = []
        ui = self.start()
        self.until(ui, lambda: ui.session.phase == "feedback")
        self.assertIsNone(ui.participant.detail)
        self.assertNotEqual(ui.participant.scene, "feedback")
        ui.abort_button.click()

    def test_screen_settings_and_off_mode(self):
        ui = Console(self.plan, self.root, headless=True, fast=True)
        self.addCleanup(ui.close)
        dialog = DeviceSettings(ui.local, ui)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.screen.currentData(), QApplication.primaryScreen().name())
        dialog.mode.setCurrentIndex(dialog.mode.findData("off"))
        self.assertFalse(dialog.screen.isEnabled())
        self.assertEqual(dialog.values()["display"]["mode"], "off")
        ui.local["display"]["mode"] = "off"
        ui.start_experiment()
        self.assertFalse(ui.participant.isVisible())
        self.assertIn("不显示", ui.run_view.values["display"][1].text())
        self.until(ui, lambda: ui.session.phase == "rating")
        QTest.keyClick(ui, Qt.Key.Key_5)
        self.assertEqual(ui.session.rating, 5)
        ui.abort_button.click()

    def test_sinusoid_and_refresh_guard(self):
        check_refresh([9.25, 14.75], 60)
        for bad in (0, 29.5, float("nan")):
            with self.assertRaises(ValueError):
                check_refresh([14.75], bad)
        self.assertEqual(luminance(10, 1, .025), 255)
        self.assertEqual(luminance(10, 1, .075), 0)
        self.assertEqual(luminance(10, 1, 0, 90), 255)
        t = np.arange(60 * 4) / 60
        for f in (9.25, 13.25, 14.75):
            levels = np.array([luminance(f, .6, x) for x in t])
            self.assertEqual((abs(np.fft.rfft(levels - levels.mean()))).argmax() / 4, f)

    def test_draw_timestamps_are_scoped_to_stimulation(self):
        view = Participant()  # render into a pixmap only
        view.prepare([Stimulus("01", 10.)], None, flicker=True)
        view.flicker = True
        view.onset, view.end = 10, 12
        view.execution = 2
        view.present("stimulus")
        with patch("bci.presentation.perf_counter", side_effect=[9., 10.025, 10.075, 12.]):
            for _ in range(4):
                view.grab()
        self.assertEqual(view.frames, [(2, .025), (2, .075)])
        self.assertEqual(view.report("window", False)["long_intervals"], 1)
        view.present("fixation")
        self.assertFalse(view.frame_timer.isActive())

    def test_early_timer_waits_for_deadline(self):
        view = Participant()
        view.deadline = 1.
        with patch("bci.presentation.perf_counter", return_value=.9995):
            view.request_frame()
        self.assertTrue(view.frame_timer.isActive())
        view.present("fixation")
        self.assertFalse(view.frame_timer.isActive())
