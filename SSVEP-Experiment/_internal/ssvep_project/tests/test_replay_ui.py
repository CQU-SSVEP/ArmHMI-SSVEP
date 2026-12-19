"""Exercise the Qt controls through the offline path without playing system audio."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea

from tests.qt_case import QtCase

from bci.app import Console
from bci.modules import Registry
from bci.plans import DEMO_PLAN, SIMULATED_PLAN, read_plan, save_plan
from bci.plan_editor import PlanEditor, SimulationEditor


class ConsoleTest(QtCase):

    def test_cli_rejects_trial_zero_before_recording(self):
        with TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, "-B", "-m", "bci", "--headless", "--fast",
                 "--trial", "0", "--output", tmp],
                capture_output=True, timeout=20,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b"--trial", result.stderr)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_cli_replacing_file_preserves_trial_unless_explicitly_overridden(self):
        with TemporaryDirectory() as tmp:
            plan = read_plan()
            plan["source"]["trial"] = 7
            plan.update(algorithm=None, paradigm=None, feedback=[])
            path = Path(tmp) / "trial7.json"
            save_plan(plan, path)
            other = Path(plan["source"]["file"]).with_name("target_04_9.75Hz.mat")
            for args, expected in (([], 7), (["--trial", "4"], 4)):
                with self.subTest(expected=expected):
                    run = subprocess.run(
                        [sys.executable, "-B", "-m", "bci", "--headless", "--fast",
                         "--output", tmp, "--plan", str(path), "--file", str(other), *args],
                        capture_output=True, timeout=20,
                    )
                    self.assertEqual(run.returncode, 0, run.stderr)
                    attempt = json.loads(run.stdout)["attempts"][0]
                    self.assertEqual(attempt["target_hz"], 9.75)
                    self.assertEqual(attempt["source_trial"], expected)

    def test_external_trial_number_survives_console_and_editor(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "external.mat"
            source.touch()
            plan = read_plan()
            plan["source"].update(file=str(source), trial=16)
            ui = Console(plan, Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.assertEqual(ui.current_plan()["source"], plan["source"])
            plan["source"].update(file=str(source.with_suffix(".h5")), trial=10000)
            source.with_suffix(".h5").touch()
            ui.load(plan)
            editor = PlanEditor(ui.current_plan())
            self.addCleanup(editor.close)
            self.assertEqual(editor.source(), plan["source"])

    def test_feedback_switch_handles_mouse_and_keyboard(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.show()
            self.app.processEvents()
            box = next(c for c in ui.checks if c.property("module") == "audio_cue")
            self.assertTrue(box.isChecked())
            QTest.mouseClick(box, Qt.MouseButton.LeftButton)
            self.assertFalse(box.isChecked())
            self.assertEqual([entry["id"] for entry in ui.current_plan()["feedback"]], ["target_highlight"])
            QTest.keyClick(box, Qt.Key.Key_Space)
            self.assertTrue(box.isChecked())
            self.assertEqual(len(ui.current_plan()["feedback"]), 2)

    def test_compact_layout_keeps_controls_visible(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.show()
            for size in ((1216, 768), (1024, 600)):
                ui.resize(*size)
                self.app.processEvents()
                for area in ui.findChildren(QScrollArea):
                    self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                for control in (ui.button, ui.chooser, ui.targets, ui.wave, ui.display_button):
                    self.assertTrue(control.isVisible())
                    self.assertFalse(control.visibleRegion().isEmpty())
            self.assertEqual(ui.title.text(), ui.plan["name"])
            self.assertFalse(ui.pause_button.isVisible())
            ui.button.click()
            ui.timer.stop()
            self.assertTrue(ui.pause_button.isVisible())
            self.assertTrue(ui.redo_button.isVisible())
            self.assertFalse(ui.display_button.isEnabled())
            ui.button.click()
            self.assertTrue(ui.display_button.isEnabled())

    def test_discovered_paradigm_and_algorithm_keep_independent_config(self):
        registry = Registry()
        for kind, key in (("algorithms", "lab_spectrum"), ("paradigms", "lab_trial")):
            registry.entries[kind, key] = dict(id=key, name=key, version="0.1.0")
        plan = read_plan()
        plan["paradigm"] = dict(id="lab_trial", config={"full_trial": True, "cue_s": .5})
        plan["algorithm"] = dict(id="lab_spectrum", config={"min_share": .25})
        with TemporaryDirectory() as tmp, patch("bci.app.Registry", return_value=registry):
            ui = Console(plan, Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            dialog = PlanEditor(ui.current_plan(), ui)
            self.assertEqual(dialog.mode.currentData(), "lab_trial")
            self.assertFalse(dialog.threshold.isEnabled())
            dialog.mode.setCurrentIndex(dialog.mode.findData("ssvep_selection"))
            self.assertNotIn("full_trial", dialog.config)
            dialog.mode.setCurrentIndex(dialog.mode.findData("lab_trial"))
            dialog.apply()
            self.assertEqual(dialog.plan, plan)
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("fbscca"))
            self.assertEqual(ui.current_plan()["algorithm"]["config"], {})
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("lab_spectrum"))
            path = Path(tmp) / "plan.json"
            ui.save_to(path)
            ui.open_path(path)
            self.assertEqual(ui.current_plan(), plan)

    def test_simulated_controls_round_trip_and_switch_to_file(self):
        with TemporaryDirectory() as tmp:
            plan = read_plan(SIMULATED_PLAN)
            ui = Console(plan, Path(tmp), headless=True, fast=True, plan_path=SIMULATED_PLAN)
            self.addCleanup(ui.close)
            ui.show()
            self.assertEqual(ui.current_plan(), plan)
            dialog = PlanEditor(plan, ui)
            self.assertEqual(dialog.source(), plan["source"])

            def change(editor):
                editor.fields["channels"].setValue(3)
                editor.fields["duration_s"].setValue(2)
                return True

            with patch.object(SimulationEditor, "exec", change):
                dialog.simulate()
            dialog.apply()
            ui.load(dialog.plan, dirty=True)
            path = Path(tmp) / "custom.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path)["source"]["channels"], 3)
            self.assertFalse(ui.display_button.isEnabled())
            ui.button.click()
            self.complete(ui)
            self.assertEqual(len(ui.values.value), 3)
            self.assertEqual(ui.session.summary["samples"], 512)
            self.assertTrue(ui.unit.isHidden())
            self.assertTrue(ui.targets.isHidden())
            self.assertFalse(ui.values.isHidden())
            self.assertNotIn("Hz", ui.prediction_header.text())
            self.assertIn("维", ui.result_info.text())
            file = read_plan()["source"]["file"]
            ui.files.setCurrentIndex(ui.files.findData(file))
            self.assertEqual(ui.current_plan()["source"], dict(file=file, trial=1))
            ui.button.click()
            self.complete(ui)
            self.assertEqual(len(ui.values.value), 8)
            self.assertEqual(ui.session.summary["samples"], 1114)
            ui.open_path(path)
            self.assertEqual(ui.current_plan(), dialog.plan)

    def test_returning_to_simulation_restores_compatible_algorithm(self):
        with TemporaryDirectory() as tmp:
            plan = read_plan(SIMULATED_PLAN)
            ui = Console(plan, Path(tmp), headless=True, fast=True, plan_path=SIMULATED_PLAN)
            self.addCleanup(ui.close)
            path = Path(tmp) / "simulation.json"
            for algorithm in (plan["algorithm"], None):
                with self.subTest(algorithm=algorithm):
                    original = dict(plan, algorithm=algorithm)
                    ui.load(original)
                    ui.files.setCurrentIndex(ui.files.findData(read_plan()["source"]["file"]))
                    ui.algorithms.setCurrentIndex(ui.algorithms.findData("fbscca"))
                    self.assertEqual(ui.current_plan()["algorithm"]["id"], "fbscca")
                    ui.files.setCurrentIndex(0)
                    self.assertEqual(ui.current_plan(), original)
                    ui.save_to(path)
                    self.assertEqual(read_plan(path), original)

    def test_stop_switch_replay(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.button.click()
            self.assertFalse(ui.files.isEnabled())
            ui.tick()
            ui.button.click()
            self.assertEqual(ui.session.summary["status"], "stopped")
            self.assertTrue(ui.files.isEnabled())
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("scca"))
            next(box for box in ui.checks if box.property("module") == "audio_cue").setChecked(False)
            ui.button.click()
            self.complete(ui)
            self.assertEqual(ui.targets.selected, 13.25)
            self.assertTrue((ui.session.directory / "preview.png").is_file())
            self.assertFalse((ui.session.directory / "cue.wav").exists())
            ui.algorithms.setCurrentIndex(ui.algorithms.count()-1)
            self.assertIsNone(ui.targets.selected)
            ui.button.click()
            self.complete(ui)
            self.assertFalse(ui.session.windows)
            self.assertEqual(ui.session.position, 1114)

    def complete(self, ui):
        for _ in range(200):
            if not ui.timer.isActive():
                break
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        self.assertEqual(ui.session.summary["status"], "complete")
        self.assertEqual(ui.state.text(), "回放完成")

    def test_editor_reorder_save_reload_and_pause(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.open_path(DEMO_PLAN)
            dialog = PlanEditor(ui.current_plan(), ui)
            dialog.name.setText("顺序验证")
            dialog.move(1)
            dialog.duplicate()
            dialog.remove()
            dialog.cue.setValue(.5)
            dialog.apply()
            ui.load(dialog.plan, dirty=True)
            ui.subject.setText("S01")
            path = Path(tmp) / "plan.json"
            ui.save_to(path)
            ui.switch_plan(0)
            ui.open_path(path)
            self.assertFalse(ui.dirty)
            self.assertEqual(ui.current_plan(), dialog.plan)
            self.assertNotIn("S01", path.read_text(encoding="utf-8"))
            ui.button.click()
            self.assertEqual(ui.session.phase, "cue")
            self.assertFalse(ui.chooser.isEnabled())
            for _ in range(5):
                ui.tick()
            ui.pause_button.click()
            self.assertFalse(ui.timer.isActive())
            self.assertTrue(ui.session.paused)
            ui.pause_button.click()
            self.assertEqual(ui.session.attempt, 2)
            ui.invalid_action.trigger()
            ui.redo_button.click()
            self.assertEqual(ui.session.attempt, 3)
            self.complete(ui)
            s = ui.session
            self.assertEqual([a["status"] for a in s.attempts[:2]], ["interrupted", "replaced"])
            self.assertTrue(s.attempts[1]["invalid"])
            self.assertEqual([a["decision"] for a in s.attempts if a["valid"]], [9.75, 13.25, 13.75])
            self.assertTrue(ui.history.isEnabled())
            self.assertTrue(ui.chooser.isEnabled())

    def test_stop_from_pause_preserves_execution(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.button.click()
            ui.tick()
            ui.pause_button.click()
            ui.button.click()
            self.assertEqual(ui.session.summary["samples"], 64)
            self.assertEqual(ui.session.summary["status"], "stopped")
            self.assertEqual(len(ui.session.attempts), 1)
            self.assertEqual(ui.session.attempts[0]["status"], "interrupted")
