"""Exercise the Qt controls through the offline path without playing system audio."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QScrollArea

from tests.qt_case import QtCase

from bci.app import Console
from bci.event_ui import MarkerEditor
from bci.modules import Registry
from bci.module_editor import FieldEditor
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

    def enter(self, ui, key, text):
        """Type into a visible module setting and leave the field."""
        editor = ui.fields[key]
        self.assertTrue(editor.isVisibleTo(ui.form), key)
        editor.control.setText(text)
        editor.control.editingFinished.emit()
        return editor

    def test_custom_fields_for_three_roles_and_invalid_input(self):
        registry = Registry()
        plan = read_plan()
        plan["paradigm"]["config"]["before"] = [{"kind": "fixation", "seconds": 1}]
        registry.entries["paradigms", "ssvep_selection"]["parameters"] = {
            "caption": dict(type="str", default=""),
            "mode": dict(type="choice", default="A", choices=["A", "B"]),
            "model": dict(type="file", default=""),
        }
        with TemporaryDirectory() as tmp, patch("bci.app.Registry", return_value=registry):
            ui = Console(plan, Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.assertEqual(ui.current_plan(), plan)
            self.enter(ui, ("paradigms", "ssvep_selection", "caption"), "test")
            ui.fields["paradigms", "ssvep_selection", "mode"].control.setCurrentIndex(1)
            self.enter(ui, ("paradigms", "ssvep_selection", "model"), "model.bin")
            key = "algorithms", "fbscca", "threshold"
            for text in ("nan", "1.5", "abc", ""):
                with self.subTest(text=text), patch("bci.app.QMessageBox.warning") as warn:
                    editor = self.enter(ui, key, text)
                    self.assertTrue(editor.error)
                    self.assertEqual(editor.control.text(), text)
                    for action in (ui.button.click, ui.start_dialog, ui.save, ui.check_plan, ui.export_plan,
                                   ui.edit):
                        warn.reset_mock()
                        action()
                        warn.assert_called_once()
                    self.assertIsNone(ui.session)
            # Another edit keeps the unfinished entry on screen.
            self.enter(ui, ("feedback", "audio_cue", "tone_hz"), "880")
            self.assertTrue(editor.error)
            self.assertFalse(self.enter(ui, key, "0.65").error)
            changed = ui.current_plan()
            self.assertEqual(changed["paradigm"]["config"],
                             dict(plan["paradigm"]["config"], mode="B", caption="test", model="model.bin"))
            self.assertEqual(changed["algorithm"]["config"]["threshold"], .65)
            self.assertEqual(changed["feedback"][1]["config"]["tone_hz"], 880)
            self.assertNotIn("mode", plan["paradigm"]["config"])

    def test_typed_value_counts_without_leaving_the_field(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.fields["algorithms", "fbscca", "threshold"].control.setText("0.9")
            ui.button.click()
            self.assertEqual(ui.session.plan["algorithm"]["config"]["threshold"], .9)
            self.complete(ui)
            self.assertEqual(ui.answer.text(), "未确认")
            self.assertEqual(ui.outcome.text(), "共解码 9 窗，未达到确认条件")
            self.assertIn("0.9", ui.rules.text())
            self.assertGreater(ui.targets.top, .9)

    def test_bounds_and_formatting_of_one_field(self):
        seen, errors = [], []
        editor = FieldEditor("count", dict(type="int", default=3, min=1, max=9))
        self.addCleanup(editor.deleteLater)
        editor.edited.connect(seen.append)
        editor.failed.connect(errors.append)
        for text in ("2.5", "0", "10", "3", " 4 "):
            editor.control.setText(text)
            editor.control.editingFinished.emit()
        self.assertEqual((seen, len(errors)), ([4], 3))
        self.assertEqual((editor.value, editor.control.text(), editor.error), (4, "4", ""))
        self.assertIn("最大 9", editor.control.toolTip())

    def test_file_list_opens_dialog_and_cancel_keeps_file(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            original = ui.current_plan()
            last = ui.files.count() - 1
            for chosen in ("", str(Path(original["source"]["file"]).with_name("target_04_9.75Hz.mat"))):
                ui.files.setCurrentIndex(last)
                with patch("bci.app.QFileDialog.getOpenFileName", return_value=(chosen, "")):
                    ui.files.activated.emit(last)
                self.assertEqual(ui.dirty, bool(chosen))
                self.assertEqual(ui.current_plan()["source"], dict(file=chosen, trial=1) if chosen else original["source"])

    def test_save_names_new_plans_and_updates_own_plans(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.assertTrue(ui.save_button.isHidden())
            path = Path(tmp) / "plans" / "我的方案.json"
            self.enter(ui, ("algorithms", "fbscca", "threshold"), "0.5")
            self.assertFalse(ui.save_button.isHidden())
            with patch("bci.app.QFileDialog.getSaveFileName", return_value=(str(path), "")) as ask:
                ui.save_button.click()
                self.assertEqual((ui.title.text(), ui.plan_path), ("我的方案", path.resolve()))
                self.enter(ui, ("algorithms", "fbscca", "threshold"), "0.6")
                ui.save_button.click()
                ask.assert_called_once()
            self.assertTrue(ui.save_button.isHidden())
            self.assertEqual(read_plan(path)["algorithm"]["config"]["threshold"], .6)
            self.assertEqual(read_plan()["algorithm"]["config"]["threshold"], .4)

    def test_wheel_never_changes_a_setting(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.show()
            before = ui.current_plan()
            for control in (ui.files, ui.trial, ui.algorithms, ui.paradigms, ui.blocks_spin):
                for delta in (120, -120):
                    point = QPointF(control.rect().center())
                    self.app.sendEvent(control, QWheelEvent(
                        point, control.mapToGlobal(point), QPoint(), QPoint(0, delta), Qt.MouseButton.NoButton,
                        Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
            self.assertEqual(ui.current_plan(), before)
            self.assertFalse(ui.dirty)

    def test_choosing_a_result_row_links_scores_and_signal(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.button.click()
            self.complete(ui)
            self.assertEqual(ui.results.rowCount(), 3)
            self.assertEqual((ui.wave.window["start"], ui.wave.window["end"]), (166, 678))
            ui.results.setCurrentCell(0, 0)
            self.assertEqual((ui.wave.window["start"], ui.wave.window["end"]), (38, 550))
            self.assertEqual(ui.targets.scores, ui.window_events[0]["details"]["scores"])
            self.assertEqual(ui.window_number.text(), "第 1 窗")
            self.assertEqual(ui.answer.text(), "13.25")

    def test_parameters_survive_switches_and_check_uses_unsaved_values(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(SIMULATED_PLAN), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            self.enter(ui, ("feedback", "value_summary", "precision"), "4")
            self.assertFalse(ui.dirty)
            ui.fields["algorithms", "channel_rms", "remove_mean"].control.setChecked(True)
            self.enter(ui, ("feedback", "value_summary", "precision"), "2")
            self.assertTrue(ui.dirty)
            saved = ui.current_plan()
            self.assertTrue(saved["algorithm"]["config"]["remove_mean"])
            self.assertEqual(saved["feedback"][0]["config"]["precision"], 2)
            ui.files.setCurrentIndex(1)
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("fbscca"))
            ui.files.setCurrentIndex(0)
            self.assertEqual(ui.current_plan(), saved)
            with patch("bci.app.show_check") as show:
                ui.check_action.trigger()
                checked = show.call_args.args[0]
            self.assertTrue(checked["parameters"]["algorithms/channel_rms"]["remove_mean"])
            self.assertFalse(list(Path(tmp).iterdir()))
            self.assertIsNone(ui.session)
            path = Path(tmp) / "updated.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path), saved)
            ui.button.click()
            self.assertFalse(ui.fields["feedback", "value_summary", "precision"].isEnabled())
            self.assertFalse(ui.check_action.isEnabled())
            self.complete(ui)
            snapshot = json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf8"))
            self.assertEqual(snapshot["parameters"], checked["parameters"])

    def test_window_edit_preserves_inactive_drafts_within_the_same_plan(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)

            self.enter(ui, ("algorithms", "fbscca", "confirmations"), "5")
            self.enter(ui, ("feedback", "audio_cue", "tone_hz"), "880")
            ui.algorithms.setCurrentIndex(ui.algorithms.findData("scca"))
            audio = next(c for c in ui.checks if c.property("module") == "audio_cue")
            audio.setChecked(False)
            ui.timing["window_s"].control.setText("1.25")
            ui.timing["window_s"].control.editingFinished.emit()
            self.enter(ui, ("paradigms", "ssvep_selection", "cue_s"), "0.5")
            self.assertEqual(ui.current_plan()["paradigm"]["config"]["cue_s"], .5)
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
                ui.check_action.trigger()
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
            self.assertFalse(ui.monitor_action.isVisible())

            def configure(dialog):
                dialog.rows.item(0, 1).setText("0")
                dialog.add("note", "42", "人工备注")
                dialog.apply()
                return dialog.result()

            with patch.object(MarkerEditor, "exec", configure):
                ui.edit_markers()
            self.assertTrue(ui.dirty)
            self.assertEqual(ui.marker_info.text(), "2 个编码")
            path = Path(tmp) / "marked.json"
            ui.save_to(path)
            self.assertEqual(read_plan(path)["markers"]["note"], dict(code=42, label="人工备注"))
            ui.button.click()
            ui.monitor_action.trigger()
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

    def test_marker_editor_rejects_duplicates(self):
        form = MarkerEditor({})
        self.addCleanup(form.close)
        form.rows.item(0, 1).setText("10")
        form.rows.item(1, 1).setText("10")
        with patch("bci.event_ui.QMessageBox.warning") as warning:
            form.apply()
            warning.assert_called_once()
        self.assertFalse(form.result())
        form.rows.item(1, 1).setText("")
        form.apply()
        self.assertEqual(form.markers, {"trial_start": dict(code=10, label="执行开始")})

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
            self.assertEqual(ui.results.item(ui.results.rowCount()-1, 0).text(), "159")
            self.assertEqual(ui.results.rowCount(), 128)
            self.assertEqual(ui.window_number.text(), "第 159 窗")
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
                sidebar = next(a for a in ui.findChildren(QScrollArea) if a.widget() is ui.form)
                for control in (ui.button, ui.start_button, ui.home_button, ui.files, ui.algorithms, ui.paradigms,
                                ui.results, ui.targets, ui.wave, ui.answer):
                    if ui.form.isAncestorOf(control):  # the settings column scrolls on small screens
                        sidebar.ensureWidgetVisible(control)
                        self.app.processEvents()
                    self.assertTrue(control.isVisible())
                    self.assertFalse(control.visibleRegion().isEmpty())
            self.assertIn(ui.plan["name"], ui.windowTitle())
            idle = (ui.save_action, ui.export_action, ui.check_action, ui.history_action)
            self.assertTrue(all(a.isEnabled() for a in idle))
            self.assertFalse(ui.monitor_action.isVisible())
            ui.button.click()
            ui.timer.stop()
            self.assertEqual(ui.button.text().strip(), "停止试跑")
            self.assertTrue(ui.monitor_action.isVisible())
            self.assertFalse(any(a.isEnabled() for a in idle))
            for control in (ui.start_button, ui.home_button, ui.form):
                self.assertFalse(control.isEnabled())
            self.assertEqual(ui.page, "plan")
            ui.button.click()
            self.assertEqual(ui.session.summary["status"], "stopped")
            self.assertTrue(ui.start_button.isEnabled())
            self.assertEqual(ui.button.text().strip(), "试跑")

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
            self.assertEqual(ui.paradigms.currentData(), "lab_trial")
            self.assertEqual(ui.current_plan(), plan)

            def choose(key):
                index = ui.paradigms.findData(key) if key else ui.paradigms.count() - 1
                ui.paradigms.setCurrentIndex(index)
                ui.paradigms.activated.emit(index)

            choose("ssvep_selection")
            self.assertEqual(ui.current_plan()["paradigm"], dict(id="ssvep_selection", config={}))
            self.assertTrue(ui.fields["paradigms", "ssvep_selection", "cue_s"].isVisibleTo(ui.form))
            choose("lab_trial")
            self.assertEqual(ui.current_plan()["paradigm"], plan["paradigm"])
            choose(None)
            self.assertIsNone(ui.current_plan()["paradigm"])
            self.assertTrue(ui.groups["schedule"].isHidden())
            choose("lab_trial")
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
            self.assertFalse(ui.flicker_line.isVisibleTo(ui.form))
            # Both paradigms bring their own list, so neither needs a recording.
            self.assertTrue(all(ui.paradigms.model().item(i).isEnabled() for i in range(ui.paradigms.count())))
            ui.button.click()
            self.complete(ui)
            self.assertEqual(len(ui.values.value), 3)
            self.assertEqual(ui.session.summary["samples"], 512)
            self.assertTrue(ui.unit.isHidden())
            self.assertTrue(ui.targets.isHidden())
            self.assertFalse(ui.values.isHidden())
            self.assertNotIn("Hz", ui.prediction_header.text())
            self.assertIn("维", ui.result_info.text())
            self.assertIn(ui.answer.text(), ui.session.info.channels)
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
        self.assertEqual(ui.state.text(), "试跑完成" if ui.mode == "trial" else "实验完成")

    def test_editor_reorder_save_reload_and_pause(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.open_path(DEMO_PLAN)
            dialog = PlanEditor(ui.current_plan(), ui)
            dialog.move(1)
            dialog.duplicate()
            dialog.remove()
            dialog.apply()
            ui.load(dialog.plan, dirty=True, keep_drafts=True)
            self.assertEqual(ui.plan_path, DEMO_PLAN)
            ui.name_edit.setText("顺序验证")
            ui.name_edit.textEdited.emit("顺序验证")
            self.enter(ui, ("paradigms", "ssvep_selection", "cue_s"), "0.5")
            expected = ui.current_plan()
            self.assertEqual(expected["name"], "顺序验证")
            path = Path(tmp) / "plan.json"
            ui.save_to(path)
            ui.open_path(DEMO_PLAN)
            ui.open_path(path)
            self.assertFalse(ui.dirty)
            self.assertEqual(ui.current_plan(), expected)
            ui.sample.setCurrentIndex(2)
            ui.button.click()
            self.assertEqual(ui.session.trials[0].annotations["target_hz"], 13.75)
            self.assertEqual(len(ui.session.trials), 1)
            self.complete(ui)
            ui.start_experiment(subject="S01")
            self.assertEqual((ui.page, ui.session.phase), ("run", "cue"))
            self.assertFalse(ui.home_button.isEnabled())
            for _ in range(5):
                ui.tick()
            ui.pause_button.click()
            self.assertFalse(ui.timer.isActive())
            self.assertTrue(ui.session.paused)
            ui.pause_button.click()
            self.assertEqual(ui.session.attempt, 2)
            self.complete(ui)
            s = ui.session
            self.assertEqual(s.attempts[0]["status"], "interrupted")
            self.assertEqual([a["decision"] for a in s.attempts if a["valid"]], [9.75, 13.25, 13.75])
            self.assertNotIn("S01", path.read_text(encoding="utf-8"))
            snapshot = json.loads((s.directory / "snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual((snapshot["subject"], snapshot["purpose"]), ("S01", "experiment"))
            self.assertEqual(ui.run_view.trials.rowCount(), 4)
            self.assertIn("3 / 3", ui.run_view.score.text())
            self.assertTrue(ui.next_button.isVisibleTo(ui))
            ui.back_button.click()
            self.assertEqual(ui.page, "plan")
            self.assertTrue(ui.home_button.isEnabled())

    def test_stop_from_pause_preserves_execution(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.start_experiment()
            ui.tick()
            ui.pause_button.click()
            ui.abort_button.click()
            self.assertEqual(ui.session.summary["samples"], 64)
            self.assertEqual(ui.session.summary["status"], "stopped")
            self.assertEqual(len(ui.session.attempts), 1)
            self.assertEqual(ui.session.attempts[0]["status"], "interrupted")

    def test_escape_stops_a_trial_run(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)
            ui.button.click()
            ui.tick()
            QTest.keyClick(ui, Qt.Key.Key_Escape)
            self.assertEqual(ui.session.summary["status"], "stopped")
            snapshot = json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf-8"))
            self.assertEqual(snapshot["purpose"], "trial")
