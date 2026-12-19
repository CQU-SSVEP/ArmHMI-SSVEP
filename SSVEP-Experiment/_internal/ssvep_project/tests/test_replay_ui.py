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
from PySide6.QtWidgets import QCheckBox, QComboBox, QLineEdit, QScrollArea

from tests.qt_case import QtCase

from bci.app import Console
from bci.event_ui import MarkerEditor
from bci.modules import Registry
from bci.module_editor import ModuleEditor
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

    def test_cli_check_does_not_open_a_session(self):
        with TemporaryDirectory() as tmp:
            command = [sys.executable, "-B", "-m", "bci", "--check", "--simulate", "--output", tmp]
            checked = subprocess.run(command, capture_output=True, timeout=20)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            report = json.loads(checked.stdout)
            self.assertFalse(report["external_output"])
            self.assertEqual((report["channels"], report["width"], report["step"]), (4, 128, 64))
            failed = subprocess.run(command + ["--algorithm", "fbscca"], capture_output=True, timeout=20)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn(b"fbscca", failed.stderr)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_custom_fields_for_three_roles_and_invalid_input(self):
        registry = Registry()
        plan = read_plan()
        plan["paradigm"]["config"]["before"] = [{"kind": "fixation", "seconds": 1}]
        registry.entries["paradigms", "ssvep_selection"]["parameters"] = {
            "caption": dict(type="str", default=""),
            "mode": dict(type="choice", default="A", choices=["A", "B"]),
            "model": dict(type="file", default=""),
        }
        form = ModuleEditor(plan, registry)
        self.addCleanup(form.close)
        form.findChild(QLineEdit, "caption").setText("test")
        form.findChild(QComboBox, "mode").setCurrentIndex(1)
        form.findChild(QLineEdit, "model").setText("model.bin")
        threshold = form.findChild(QLineEdit, "threshold")
        threshold.setText("nan")
        with patch("bci.module_editor.QMessageBox.warning") as warn:
            form.apply()
            warn.assert_called_once()
        self.assertFalse(form.result())
        threshold.setText("0.65")
        form.findChild(QLineEdit, "tone_hz").setText("880")
        form.apply()
        self.assertTrue(form.result())
        self.assertEqual(form.plan["paradigm"]["config"],
                         dict(plan["paradigm"]["config"], mode="B", caption="test", model="model.bin"))
        self.assertEqual(form.plan["algorithm"]["config"]["threshold"], .65)
        self.assertEqual(form.plan["feedback"][1]["config"]["tone_hz"], 880)
        self.assertEqual(plan, dict(read_plan(), paradigm=plan["paradigm"]))
        self.assertNotIn("mode", plan["paradigm"]["config"])

    def test_parameters_survive_switches_and_check_uses_unsaved_values(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(SIMULATED_PLAN), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            with patch.object(ModuleEditor, "exec", return_value=0):
                ui.parameters_button.click()
            self.assertFalse(ui.dirty)

            def change(editor):
                editor.findChild(QCheckBox, "remove_mean").setChecked(True)
                editor.findChild(QLineEdit, "precision").setText("2")
                editor.apply()
                return editor.result()

            with patch.object(ModuleEditor, "exec", change):
                ui.parameters_button.click()
            self.assertTrue(ui.dirty)
            saved = ui.current_plan()
            self.assertTrue(saved["algorithm"]["config"]["remove_mean"])
            self.assertEqual(saved["feedback"][0]["config"]["precision"], 2)
            ui.files.setCurrentIndex(1)
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("fbscca"))
            ui.files.setCurrentIndex(0)
            self.assertEqual(ui.current_plan(), saved)
            with patch("bci.app.show_check") as show:
                ui.check_button.click()
                checked = show.call_args.args[0]
            self.assertTrue(checked["parameters"]["algorithms/channel_rms"]["remove_mean"])
            self.assertFalse(list(Path(tmp).iterdir()))
            self.assertIsNone(ui.session)
            path = Path(tmp) / "updated.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path), saved)
            ui.button.click()
            self.assertFalse(ui.parameters_button.isEnabled())
            self.assertFalse(ui.check_button.isEnabled())
            self.complete(ui)
            snapshot = json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf8"))
            self.assertEqual(snapshot["parameters"], checked["parameters"])

    def test_window_edit_preserves_inactive_drafts_within_the_same_plan(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)

            def change(editor):
                editor.findChild(QLineEdit, "confirmations").setText("5")
                editor.findChild(QLineEdit, "tone_hz").setText("880")
                editor.apply()
                return editor.result()

            def resize_window(editor):
                editor.width.setValue(1.25)
                editor.apply()
                return editor.result()

            with patch.object(ModuleEditor, "exec", change):
                ui.parameters_button.click()
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("scca"))
            audio = next(c for c in ui.checks if c.property("module") == "audio_cue")
            audio.setChecked(False)
            with patch.object(PlanEditor, "exec", resize_window):
                ui.edit_button.click()
            self.assertEqual(ui.current_plan()["algorithm"]["config"], {})
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("fbscca"))
            audio.setChecked(True)
            updated = ui.current_plan()
            self.assertEqual(updated["window_s"], 1.25)
            self.assertEqual(updated["algorithm"]["config"]["confirmations"], 5)
            self.assertEqual(updated["feedback"][-1]["config"]["tone_hz"], 880)
            ui.load(read_plan())
            self.assertEqual(ui.current_plan(), read_plan())

    def test_feedback_order_matches_saved_plan_and_preflight(self):
        with TemporaryDirectory() as tmp:
            plan = read_plan()
            plan["feedback"].reverse()
            ui = Console(plan, Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            path = Path(tmp) / "ordered.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path), plan)
            with patch("bci.app.show_check") as show:
                ui.check_button.click()
            report = show.call_args.args[0]
            expected = [entry["id"] for entry in plan["feedback"]]
            self.assertEqual([k for k in report["modules"] if k.startswith("feedback/")],
                             ["feedback/" + k for k in expected])
            ui.button.click()
            self.complete(ui)
            self.assertEqual([e["module"] for e in ui.session.feedback_events], expected)

    def test_marker_editor_monitor_and_manual_action(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(SIMULATED_PLAN), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.assertFalse(ui.monitor_button.isEnabled())
            editor = PlanEditor(ui.current_plan(), ui)

            def configure(dialog):
                dialog.rows.item(0, 1).setText("0")
                dialog.add("note", "42", "人工备注")
                dialog.apply()
                return dialog.result()

            with patch.object(MarkerEditor, "exec", configure):
                editor.marker_button.click()
            editor.apply()
            ui.load(editor.plan, dirty=True)
            path = Path(tmp) / "marked.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path)["markers"]["note"], dict(code=42, label="人工备注"))
            ui.button.click()
            ui.monitor_button.click()
            self.assertTrue(ui.monitor.isVisible())
            ui.marker_menu.actions()[0].trigger()
            ui.monitor.refresh()
            self.assertEqual(ui.monitor.events.item(0, 2).text(), "42")
            self.assertEqual(ui.session.marker_count, 2)
            self.complete(ui)
            self.assertFalse(ui.monitor.timer.isActive())
            self.assertIn("峰值", ui.monitor.metrics[0].text())
            ui.load(read_plan())
            self.assertIsNone(ui.monitor)
            self.assertNotIn("markers", ui.current_plan())

    def test_marker_editor_rejects_duplicates_and_separates_paradigms(self):
        editor = PlanEditor(read_plan())
        self.addCleanup(editor.close)
        form = MarkerEditor({}, editor)
        form.rows.item(0, 1).setText("10")
        form.rows.item(1, 1).setText("10")
        with patch("bci.event_ui.QMessageBox.warning") as warning:
            form.apply()
            warning.assert_called_once()
        self.assertFalse(form.result())
        form.rows.item(1, 1).setText("")
        form.apply()
        editor.marker_tables[editor.active_id] = form.markers
        editor.mode.setCurrentIndex(editor.mode.count() - 1)
        editor.apply()
        self.assertNotIn("markers", editor.plan)

    def test_waveform_and_confirmed_index_survive_dropping_old_rows(self):
        with TemporaryDirectory() as tmp:
            plan = read_plan(SIMULATED_PLAN)
            plan["source"]["duration_s"] = 40
            ui = Console(plan, Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.button.click()
            ui.timer.stop()
            s = ui.session
            for _ in range(400):
                if s.done:
                    break
                if s.pending:
                    s.pending.result(timeout=5)
                ui.tick()
            self.assertEqual(s.summary["windows"], 159)
            self.assertIn("159", ui.outcome.text())
            self.assertEqual(ui.cells[-1][0].text(), "159")
            self.assertFalse(ui.wave.grab().isNull())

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
