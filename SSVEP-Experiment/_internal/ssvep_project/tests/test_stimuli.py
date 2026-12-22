"""Stimulus lists: SSVEP targets, imagery classes, their pictures, their editor and custom drawing."""
from copy import deepcopy
from importlib import invalidate_caches
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
import wave

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QFileDialog, QMessageBox

from tests.qt_case import QtCase

import bci
from bci.app import Console
from bci.drawing import SHAPES, Scene, is_animated, paint, picture, symbol
from bci.markers import run_markers
from bci.modules import KINDS, Registry
from bci.plans import (BUILTIN_PLANS, DEFAULT_PLAN, DIRECTIONS_PLAN, IMAGERY_PLAN, entries, fit_signal, generated,
                       read_plan, save_plan, set_sources, source_kind, sources, trial_items, validate)
from bci.portable import export_plan, provenance
from bci.session import Session, preflight
from bci.stimuli import ICONS, Stimulus, is_correct, target_text, validate_stimuli
from bci.stimulus_editor import Preview, StimulusEditor
from bci.storage.history import recordings
from bci.tones import tone_file

# Two frames, red for 0.2 s then blue for 0.3 s.
GIF = bytes.fromhex(
    "47494638396102000200f00000ff00000000ff21ff0b4e45545343415045322e30030100000021f904001400000"
    "02c000000000200020000020284510021f904001e00000" "02c00000000020002000002028c5300" "3b")


def run(session):
    while not session.done:
        if session.pending:
            session.pending.result(timeout=10)
        session.advance(session.next_tick())
    return session


def paint_scene(scene, paradigm=None):
    image = QImage(480, 320, QImage.Format.Format_RGB32)
    image.fill(QColor("#101927"))
    p = QPainter(image)
    paint(p, QRectF(0, 0, 480, 320), scene, paradigm)
    p.end()
    return image


class StimulusCase(QtCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.registry = Registry()

    def picture_file(self, name="cue.png", color="#ff0000"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if name.endswith(".gif"):
            path.write_bytes(GIF)
        else:
            image = QImage(8, 8, QImage.Format.Format_RGB32)
            image.fill(QColor(color))
            self.assertTrue(image.save(str(path)))
        return path

    def console(self, path, **options):
        ui = Console(read_plan(path), self.root / "runs", headless=True, fast=True, plan_path=path, **options)
        self.addCleanup(ui.close)
        ui.show()
        return ui

    def finish(self, ui):
        while ui.running:
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()


class PlanTests(StimulusCase):
    def test_every_built_in_plan_passes_the_check(self):
        for path in BUILTIN_PLANS:
            with self.subTest(path=path.name, folder=path.parent.name):
                self.assertGreater(preflight(read_plan(path))["trials"], 0)

    def test_mistakes_in_a_list_are_named(self):
        for items, message in (([], "1～100"), ([{}], "名称"), ([dict(name=" a")], "名称"),
                               ([dict(name="a"), dict(name="a")], "重复"),
                               ([dict(name="a", hz=8), dict(name="b", hz=8.0)], "重复"),
                               ([dict(name="a", hz=8), dict(name="b")], "每个刺激"),
                               ([dict(name="a", hz=0)], "频率"), ([dict(name="a", hz=True)], "频率"),
                               ([dict(name="a", phase_deg=400)], "相位"), ([dict(name="a", image="@icon/x")], "图标"),
                               ([dict(name="a", motion=1)], "motion"), ([dict(name="a", sound=5)], "提示音"),
                               ([dict(name="a", code=1), dict(name="b", code=1)], "标记码")):
            with self.subTest(items=items), self.assertRaisesRegex(ValueError, message):
                validate_stimuli(items)
        plan = read_plan(DIRECTIONS_PLAN)
        for item in entries(plan):
            item.pop("hz")
        with self.assertRaisesRegex(ValueError, "频率"):
            validate(plan, self.registry)

    def test_code_shared_with_an_event_is_refused(self):
        plan = read_plan(IMAGERY_PLAN)
        entries(plan)[0]["code"] = 2
        with self.assertRaisesRegex(ValueError, "冲突"):
            run_markers(plan, self.registry)

    def test_generated_trials_follow_the_list(self):
        plan = read_plan(IMAGERY_PLAN)
        plan["paradigm"]["config"].update(repeats=2, active_s=1)
        items = trial_items(plan, self.registry)
        self.assertEqual([item["stimulus"] for item in items], ["左手", "右手", "双脚", "静息"] * 2)
        self.assertEqual({item["duration_s"] for item in items}, {1})
        self.assertEqual(len({item["trial"] for item in items}), 8)
        plan["paradigm"]["config"].pop("active_s")
        self.assertEqual(trial_items(plan, self.registry)[0]["duration_s"], 4)  # the declared default
        named = dict(items[1], duration_s=1)
        set_sources(plan, [named])
        self.assertFalse(generated(plan))
        self.assertEqual(trial_items(plan, self.registry), [named])

    def test_chosen_targets_become_the_decoder_candidates(self):
        session = run(Session(read_plan(DIRECTIONS_PLAN), self.root))
        self.assertEqual(session.info.frequencies, (9.25, 11.25, 13.25, 10.75))
        self.assertEqual([(row["target"], row["target_hz"], row["decision"]) for row in session.attempts],
                         [("左", 9.25, 9.25), ("右", 11.25, 11.25), ("上", 13.25, 13.25), ("下", 10.75, 10.75)])
        self.assertTrue(all(map(is_correct, session.attempts)))
        self.assertEqual(target_text(session.attempts[0]), "左  9.25\u00a0Hz")
        self.assertEqual(session.trials[0].info.frequencies[2], 13.25)  # the recording itself keeps all twelve

    def test_list_and_recording_must_agree(self):
        plan = read_plan(DIRECTIONS_PLAN)
        entries(plan)[0]["hz"] = 8
        with self.assertRaisesRegex(ValueError, "不包含 8 Hz"):
            preflight(plan)
        plan = read_plan(DIRECTIONS_PLAN)
        plan["paradigm"]["config"]["stimuli"] = entries(plan)[1:]
        with self.assertRaisesRegex(ValueError, "9.25 Hz，不在刺激列表中"):
            preflight(plan)
        plan = read_plan(IMAGERY_PLAN)
        plan.pop("schedule")
        set_sources(plan, sources(read_plan()))
        with self.assertRaisesRegex(ValueError, "没有标明类别"):
            preflight(plan)

    def test_recorded_classes_replay_with_the_same_cue(self):
        plan = read_plan(IMAGERY_PLAN)
        plan["paradigm"]["config"].update(repeats=1, active_s=1)
        plan.pop("schedule")
        session = run(Session(plan, self.root))
        record = recordings(self.root)[0]
        draft = record.replay_plan(record.attempts[2])
        self.assertEqual(source_kind(sources(draft)[0]), "file")
        again = run(Session(draft, self.root / "again"))
        self.assertEqual([row["target"] for row in again.attempts], ["双脚"])
        self.assertEqual(again.summary["samples"], 250)
        # The recording carries its own code; the replay writes the plan's code again.
        self.assertEqual(again.source_marker_count, 4)
        self.assertEqual(session.info.frequencies, ())

    def test_signal_follows_the_list(self):
        plan = read_plan()
        plan["paradigm"]["config"]["stimuli"] = [dict(name="A", hz=9.25), dict(name="B", hz=14.75)]
        note = fit_signal(plan, self.registry)
        self.assertIn("2 个目标的内置数据", note)
        self.assertEqual([Path(item["file"]).stem[:9] for item in sources(plan)], ["target_01", "target_12"])
        self.assertEqual(plan["algorithm"]["id"], "fbscca")
        self.assertEqual(fit_signal(plan, self.registry), "")
        entries(plan)[0]["hz"] = 8
        self.assertIn("不能解码", fit_signal(plan, self.registry))
        self.assertTrue(generated(plan))
        self.assertIsNone(plan["algorithm"])
        session = run(Session(plan, self.root))
        self.assertEqual([row["target_hz"] for row in session.attempts], [8, 14.75])
        self.assertEqual(session.info.frequencies, (8, 14.75))

    def test_pictures_and_sounds_travel_with_the_plan(self):
        folder = self.root / "library"
        near, far = self.picture_file("library/images/left.png"), self.picture_file("elsewhere/right.png", "#00ff00")
        tone_file(folder, "go.wav", 500)
        plan = read_plan(IMAGERY_PLAN)
        entries(plan)[0].update(image=str(near), sound=str(folder / "go.wav"))
        entries(plan)[1]["image"] = str(far)
        save_plan(plan, folder / "mine.json")
        saved = entries(json.loads((folder / "mine.json").read_text(encoding="utf-8")))
        self.assertEqual((saved[0]["image"], saved[0]["sound"]), ("images/left.png", "go.wav"))
        self.assertEqual(saved[1]["image"], str(far))
        loaded = read_plan(folder / "mine.json")
        self.assertEqual(entries(loaded), entries(plan))
        exported = read_plan(export_plan(loaded, self.root / "moved", self.registry))
        for item, key in ((entries(exported)[0], "image"), (entries(exported)[0], "sound"),
                          (entries(exported)[1], "image")):
            self.assertTrue(Path(item[key]).is_relative_to((self.root / "moved").resolve()))
            self.assertTrue(Path(item[key]).is_file())
        self.assertEqual(preflight(exported)["warnings"], [])
        before = provenance(loaded, self.registry)
        self.picture_file("elsewhere/right.png", "#0000ff")
        self.assertNotEqual(before["revision"], provenance(loaded, self.registry)["revision"])
        far.unlink()
        with self.assertRaisesRegex(ValueError, "第 2 个刺激的图标 找不到文件"):
            preflight(loaded)


class PictureTests(StimulusCase):
    def test_every_icon_draws_and_moves(self):
        self.assertEqual(SHAPES.keys(), ICONS.keys())
        for name in ICONS:
            images = []
            for elapsed in (0, .8):
                image = QImage(64, 64, QImage.Format.Format_RGB32)
                image.fill(0)
                p = QPainter(image)
                symbol(p, QRectF(0, 0, 64, 64), "@icon/" + name, "white", elapsed, True)
                p.end()
                images.append(image)
            with self.subTest(icon=name):
                self.assertTrue(any(images[0].pixelColor(x, y).value() > 200 for x in range(64) for y in range(64)))
                self.assertEqual(images[0] == images[1], name in ("rest", "home"))

    def test_animated_picture_uses_its_own_timing(self):
        path = str(self.picture_file("move.gif"))
        self.assertEqual([round(end, 3) for end, _ in picture(path)], [.2, .5])
        stimulus = Stimulus("左手", image=path, motion=True)
        self.assertTrue(is_animated(stimulus))

        def middle(elapsed, moving=True, phase="stimulus"):
            image = paint_scene(Scene(phase, elapsed, (stimulus,), 0, moving=moving))
            return image.pixelColor(240, 140).name()
        self.assertEqual([middle(t) for t in (.1, .3, .6)], ["#ff0000", "#0000ff", "#ff0000"])
        self.assertEqual(middle(.3, moving=False), "#ff0000")
        self.assertEqual(middle(.3, phase="cue"), "#ff0000")

    def test_unreadable_picture_stops_before_the_first_trial(self):
        broken = self.root / "broken.png"
        broken.write_text("not a picture")
        plan = read_plan(DIRECTIONS_PLAN)
        entries(plan)[0]["image"] = str(broken)
        save_plan(plan, self.root / "plan.json")
        ui = self.console(self.root / "plan.json")
        ui.start_experiment()
        self.assertEqual(ui.session.summary["status"], "failed")
        self.assertEqual(ui.session.summary["samples"], 0)
        self.assertIn("无法读取图片 broken.png", ui.session.summary["error"])

    def test_own_phase_replaces_the_shared_step(self):
        class Look:
            columns, contrast, phase_step_deg = 2, 1, 90
        stimuli = (Stimulus("a", 10, 0.), Stimulus("b", 10.5, 270.))
        image = paint_scene(Scene("stimulus", 0, stimuli, flicker=True, moving=True), Look)
        self.assertEqual(image.pixelColor(60, 100).value(), 128)
        self.assertEqual(image.pixelColor(290, 100).value(), 0)


class EditorTests(StimulusCase):
    def editor(self, path, refresh=60):
        dialog = StimulusEditor(read_plan(path), self.registry, refresh)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_recorded_targets_stay_out_of_the_plan_until_edited(self):
        dialog = self.editor(DEFAULT_PLAN)
        self.assertEqual(len(dialog.items), 12)
        self.assertIn("可以直接试跑解码", dialog.message.text())
        dialog.apply()
        self.assertFalse(entries(dialog.plan))
        dialog.field(0, "name").setText("抓取")
        dialog.field(0, "name").textEdited.emit("抓取")
        dialog.apply()
        self.assertEqual(entries(dialog.plan)[0], dict(name="抓取", hz=9.25, phase_deg=0))
        self.assertEqual(source_kind(sources(dialog.plan)[0]), "file")
        again = StimulusEditor(dialog.plan, self.registry)
        self.addCleanup(again.deleteLater)
        again.reset()
        again.apply()
        self.assertFalse(entries(again.plan))

    def test_batch_fill_sets_count_frequencies_and_phases(self):
        dialog = self.editor(DIRECTIONS_PLAN)
        dialog.spread(6, 8, .5, 90)
        self.assertEqual([item["hz"] for item in dialog.items], [8, 8.5, 9, 9.5, 10, 10.5])
        self.assertEqual([item["phase_deg"] for item in dialog.items], [0, 90, 180, 270, 0, 90])
        self.assertEqual([item["name"] for item in dialog.items], ["左", "右", "上", "下", "05", "06"])
        self.assertIn("模拟信号", dialog.message.text())
        dialog.apply()
        self.assertTrue(generated(dialog.plan))
        self.assertIsNone(dialog.plan["algorithm"])
        self.assertIn("不能解码", dialog.note)
        validate(dialog.plan, self.registry)

    def test_frequency_above_the_screen_is_flagged(self):
        dialog = self.editor(DIRECTIONS_PLAN)
        dialog.field(1, "hz").setValue(30)
        self.assertIn("须低于 30 Hz", dialog.message.text())
        dialog.field(1, "hz").setValue(9.25)
        self.assertIn("重复", dialog.message.text())
        with patch.object(QMessageBox, "warning") as warning:
            dialog.apply()
        warning.assert_called_once()

    def test_classes_rows_files_and_order(self):
        dialog = self.editor(IMAGERY_PLAN)
        self.assertEqual(dialog.fields, ["image", "motion", "sound", "code"])
        dialog.append()
        self.assertEqual(dialog.items[-1], dict(name="类别 5", code=15))
        path = self.picture_file("move.gif")
        image = dialog.field(4, "image")
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            image.activated.emit(image.count() - 1)
        self.assertEqual(Path(dialog.items[4]["image"]), path.resolve())
        self.assertEqual(image.currentText(), "move.gif")
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")):
            image.activated.emit(image.count() - 1)
        self.assertEqual(image.currentText(), "move.gif")  # cancelling keeps the choice
        sound = dialog.field(4, "sound")
        sound.activated.emit(sound.findData(880))
        dialog.field(4, "motion").setChecked(True)
        self.assertEqual((dialog.items[4]["sound"], dialog.items[4]["motion"]), (880, True))
        dialog.move(-1)
        self.assertEqual([item["name"] for item in dialog.items], ["左手", "右手", "双脚", "类别 5", "静息"])
        dialog.table.setCurrentCell(0, 0)
        dialog.remove()
        dialog.apply()
        self.assertEqual([item["name"] for item in entries(dialog.plan)], ["右手", "双脚", "类别 5", "静息"])
        self.assertEqual(len(trial_items(dialog.plan, self.registry)), 20)

    def test_preview_shows_the_paradigm_and_its_problems(self):
        dialog = self.editor(IMAGERY_PLAN)
        dialog.table.setCurrentCell(1, 0)
        self.assertEqual(dialog.preview.target, 1)
        self.assertFalse(dialog.preview.grab().isNull())
        self.assertEqual(dialog.preview.problem, "")
        with patch("bci.stimulus_editor.perf_counter", return_value=dialog.preview.started + 2):
            self.assertEqual(dialog.preview.scene().phase, "stimulus")
        dialog.set(dialog.items[1], "name", "左手")
        self.assertIn("重复", dialog.preview.problem)
        self.assertIsInstance(dialog.preview, Preview)


class ConsoleTests(StimulusCase):
    def test_imagery_plan_runs_with_its_own_pictures(self):
        plan = read_plan(IMAGERY_PLAN)
        plan["paradigm"]["config"].update(repeats=1, active_s=1)
        plan["schedule"].update(blocks=1)
        save_plan(plan, self.root / "plan.json")
        ui = self.console(self.root / "plan.json")
        self.assertEqual(ui.shown.text(), "4 个")
        self.assertEqual(ui.shown.toolTip(), "左手、右手、双脚、静息")
        self.assertEqual(ui.per_block.text(), "4 个（4 × 1 次）")
        self.assertEqual(ui.sample.count(), 4)
        self.assertFalse(ui.flicker_line.isVisibleTo(ui.form))
        self.assertFalse(ui.list_button.isVisibleTo(ui.form))
        self.assertTrue(ui.lines["paradigms", "motor_imagery", "active_s"].isVisibleTo(ui.form))
        ui.sample.setCurrentIndex(2)
        ui.button.click()
        self.assertEqual(ui.session.labels, {"target": "双脚"})
        self.assertEqual(ui.target.text(), "双脚")
        self.finish(ui)
        self.assertTrue((ui.session.directory / "subject-cue.png").is_file())
        self.assertTrue((ui.session.directory / "subject-running.png").is_file())
        ui.start_experiment("S01")
        ui.session.advance(ui.session.cue)
        ui.update_phase()
        self.assertEqual(ui.run_view.phase.text(), "想象")
        self.finish(ui)
        self.assertEqual(ui.session.summary["valid_trials"], 4)
        shown = {ui.run_view.trials.item(row, 2).text() for row in range(4)}
        self.assertEqual(shown, {"左手", "右手", "双脚", "静息"})
        self.assertFalse(ui.marker_menu.actions())  # class codes are automatic, not buttons

    def test_switching_paradigms_changes_and_restores_the_signal(self):
        ui = self.console(DEFAULT_PLAN)
        original = ui.current_plan()

        def choose(key):
            ui.paradigms.setCurrentIndex(ui.paradigms.findData(key))
            ui.choose_paradigm()
        choose("motor_imagery")
        plan = ui.current_plan()
        self.assertTrue(generated(plan))
        self.assertIsNone(plan["algorithm"])
        self.assertIn("模拟信号", ui.path.text())
        self.assertEqual(ui.files.count(), 2)  # the simulation and 选择其他文件…
        validate(plan, self.registry)
        choose("ssvep_selection")
        plan = ui.current_plan()
        for key in ("source", "algorithm", "feedback"):
            self.assertEqual(plan[key], original[key])
        self.assertFalse(entries(plan))
        self.assertEqual(ui.shown.text(), "按信号文件")

    def test_simulated_ssvep_starts_from_the_default_targets(self):
        ui = self.console(IMAGERY_PLAN)
        ui.paradigms.setCurrentIndex(ui.paradigms.findData("ssvep_selection"))
        ui.choose_paradigm()
        plan = ui.current_plan()
        self.assertEqual([item["hz"] for item in entries(plan)], [9.25, 11.25, 13.25, 10.75])
        self.assertTrue(ui.flicker_line.isVisibleTo(ui.form))
        self.assertFalse(ui.lines["paradigms", "ssvep_selection", "phase_step_deg"].isVisibleTo(ui.form))
        self.assertEqual(ui.targets.frequencies, (9.25, 11.25, 13.25, 10.75))

    def test_edit_applies_the_list_and_explains_the_signal(self):
        ui = self.console(DEFAULT_PLAN)

        def edit(dialog):
            dialog.spread(3, 8, 1, 0)
            dialog.apply()
            return True
        with patch.object(StimulusEditor, "exec", edit):
            ui.edit_stimuli()
        self.assertTrue(ui.dirty)
        self.assertEqual(ui.shown.toolTip(), "01、02、03")
        self.assertIn("不能解码", ui.path.text())
        self.assertEqual(ui.per_block.text(), "3 个（3 × 1 次）")
        ui.button.click()
        self.finish(ui)
        self.assertEqual(ui.session.summary["status"], "complete")
        self.assertEqual(ui.session.labels, {"target": "01", "target_hz": 8})

    def test_cue_sound_plays_once_per_attempt(self):
        plan = read_plan(IMAGERY_PLAN)
        plan.pop("schedule")
        plan["paradigm"]["config"].update(repeats=1, active_s=1)
        plan["paradigm"]["config"].pop("before")
        wav = self.root / tone_file(self.root, "go.wav", 600)["file"]
        entries(plan)[0]["sound"] = 440
        entries(plan)[1]["sound"] = str(wav)
        save_plan(plan, self.root / "plan.json")
        ui = self.console(self.root / "plan.json")
        with patch.object(ui, "play_sound") as play:
            ui.start_experiment()
            self.finish(ui)
        self.assertEqual([call.args[0]["file"] for call in play.call_args_list], ["cue-440Hz.wav", str(wav)])
        with wave.open(str(ui.session.directory / "cue-440Hz.wav")) as sound:
            self.assertGreater(sound.getnframes(), 0)
        wav.write_text("not a sound")
        ui.start_experiment()
        self.assertIn("无法读取提示音", ui.session.summary["error"])


class CustomDrawingTests(StimulusCase):
    """A module placed in the paradigms folder draws its own picture."""
    CODE = """from bci.components import CuedParadigm

class Own(CuedParadigm):
    scenes = []
    def after_decision(self, decision):
        return "running"
    def draw(self, painter, rect, scene):
        self.scenes.append((scene.phase, scene.target, scene.stimuli[scene.target].options.get("color")))
        if self.before is None or scene.stimuli[scene.target].options.get("fail"):
            raise RuntimeError("画笔坏了")
        if scene.phase == "cue":
            return False
        painter.fillRect(rect, scene.stimuli[scene.target].options["color"])

def create(config, info):
    return Own(config, info.rate)
"""

    def setUp(self):
        super().setUp()
        modules = self.root / "modules"
        real = Path(bci.__file__).parent
        for kind in KINDS:
            (modules / kind).mkdir(parents=True)
        folder = modules / "paradigms" / "own_picture"
        folder.mkdir()
        (folder / "module.py").write_text(self.CODE, encoding="utf-8")
        (folder / "module.json").write_text(json.dumps(dict(id="own_picture", name="自绘", version="1")),
                                            encoding="utf-8")
        self.enterContext(patch("bci.modules.ROOT", modules))
        self.enterContext(patch.object(bci, "__path__", [str(modules), str(real)]))
        self.addCleanup(sys.modules.pop, "bci.paradigms.own_picture.module", None)
        for name in ("bci.paradigms.own_picture",):
            self.addCleanup(sys.modules.pop, name, None)
        self.saved = {name: sys.modules.pop(name) for name in list(sys.modules)
                      if name == "bci.paradigms" or name.startswith("bci.paradigms.")}
        self.addCleanup(sys.modules.update, self.saved)
        invalidate_caches()
        self.plan = read_plan(IMAGERY_PLAN)
        self.plan.pop("schedule")
        self.plan["paradigm"] = dict(id="own_picture", config=dict(
            stimuli=[dict(name="红", color="#ff0000")], cue_s=.1))
        self.plan["source"]["duration_s"] = .5

    def console_with(self, plan):
        ui = Console(plan, self.root / "runs", headless=True, fast=True)
        self.addCleanup(ui.close)
        ui.show()
        return ui

    def test_module_draws_and_can_fall_back(self):
        ui = self.console_with(self.plan)
        ui.button.click()
        self.finish(ui)
        self.assertEqual(ui.session.summary["status"], "complete")
        module = sys.modules["bci.paradigms.own_picture.module"]
        self.assertEqual({row[0] for row in module.Own.scenes}, {"cue", "stimulus"})
        image = QImage(str(ui.session.directory / "subject-running.png"))
        self.assertEqual(image.pixelColor(10, 10).name(), "#ff0000")
        cue = QImage(str(ui.session.directory / "subject-cue.png"))
        self.assertEqual(cue.pixelColor(10, 10).name(), "#101927")

    def test_error_in_drawing_stops_the_run_with_its_message(self):
        plan = deepcopy(self.plan)
        entries(plan)[0]["fail"] = True
        ui = self.console_with(plan)
        ui.button.click()
        self.finish(ui)
        self.assertEqual(ui.session.summary["status"], "failed")
        self.assertIn("画笔坏了", ui.session.summary["error"])
