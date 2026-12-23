"""Blocks, the home page, plan files edited elsewhere, this computer's settings and device outputs.

No Recorder, network peer or visible window: Recorder is a local test socket and the arm a fake object.
One test drives the real MuJoCo physics without a viewer; it is skipped where mujoco is not installed.
"""
from contextlib import nullcontext
from datetime import datetime
import json
import os
import sys
import time
import types
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMessageBox

from tests.qt_case import QtCase

from bci.app import Console, find_manual
from bci.arm import ArmOutput, simulation_ready
from bci.devices.recorder import RecorderCheck
from bci.home import TEMPLATES, when
from bci.local import DEFAULTS, read_local, remember_plan, save_local
from bci.plans import (DEMO_PLAN, SCHEDULE, expand, read_plan, save_plan, schedule, set_schedule,
                       set_sources, sources, validate, write_json)
from bci.session import Session


class FakeArm:
    """Stands in for mujoco_arm.receiver.PandaCodeReceiver."""
    def __init__(self, broken=False):
        self.moves, self.held, self.closed, self.broken = [], 0, False, broken

    def receive(self, code):
        if self.broken or code not in ("LEFT", "RIGHT", "HOME"):
            raise ValueError(f"Panda 接收端暂无代号 {code} 对应的动作。")
        self.moves.append(code)
        return {"LEFT": "左摆", "RIGHT": "右摆", "HOME": "回到初始位"}[code]

    def hold(self):
        self.held += 1

    def close(self):
        self.closed = True


class FakePhysics:
    """Replaces only mujoco_arm.simulate, so the real receiver code runs without MuJoCo."""
    class Controller:
        def __init__(self):
            self.calls = []

        def validate_gripper_width(self, width):
            self.calls.append(("check", width))

        def move_joints(self, angles, seconds):
            self.calls.append(("move", [round(float(np.rad2deg(a))) for a in angles], seconds))

        def set_gripper_width(self, width):
            self.calls.append(("grip", width))

        def hold_position(self):
            self.calls.append(("hold",))

    class Viewer:
        def __init__(self):
            self.running, self.synced = True, 0

        def is_running(self):
            return self.running

        def lock(self):
            return nullcontext()

        def sync(self):
            self.synced += 1

        def close(self):
            self.running = False

    class PandaSimulation:
        made = []

        def __init__(self, scripted=True):
            self.scripted, self.elapsed = scripted, 0.0
            self.controller = FakePhysics.Controller()
            self.viewer = None
            FakePhysics.PandaSimulation.made.append(self)

        def advance(self, elapsed):
            self.elapsed += elapsed

        def open_viewer(self):
            self.viewer = FakePhysics.Viewer()
            return self.viewer


def run(session):
    while not session.done:
        if session.pending:
            session.pending.result(timeout=10)
        session.advance(session.next_tick())
    return session


def events(directory):
    return [json.loads(line) for line in (directory / "events.jsonl").read_text(encoding="utf-8").splitlines()]


class ScheduleTest(QtCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = read_plan(DEMO_PLAN)
        self.plan.update(algorithm=None, feedback=[])

    def test_schedule_is_saved_only_when_it_differs_and_checked(self):
        set_schedule(self.plan, blocks=1, shuffle=False)
        self.assertNotIn("schedule", self.plan)
        set_schedule(self.plan, blocks=3, block_rest_s=2.5)
        self.assertEqual(self.plan["schedule"], dict(blocks=3, block_rest_s=2.5))
        self.assertEqual(schedule(self.plan), dict(SCHEDULE, blocks=3, block_rest_s=2.5))
        path = self.root / "blocks.json"
        save_plan(self.plan, path)
        self.assertEqual(read_plan(path)["schedule"], self.plan["schedule"])
        for bad in (dict(blocks=0), dict(blocks=1.5), dict(shuffle="yes"), dict(block_rest_s=-1), dict(order=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(dict(self.plan, schedule=bad))
        single = read_plan()
        single["paradigm"] = None
        with self.assertRaisesRegex(ValueError, "范式"):
            validate(dict(single, schedule=dict(blocks=2)))

    def test_shuffle_is_per_block_and_repeatable_with_a_seed(self):
        set_schedule(self.plan, blocks=4, shuffle=True)
        order = expand(self.plan, seed=3)
        self.assertEqual(order, expand(self.plan, seed=3))
        self.assertEqual([block for block, _ in order], [1] * 3 + [2] * 3 + [3] * 3 + [4] * 3)
        for block in range(4):
            self.assertEqual(sorted(i for _, i in order[block * 3:block * 3 + 3]), [0, 1, 2])
        set_schedule(self.plan, shuffle=False)
        self.assertEqual([i for _, i in expand(self.plan)], [0, 1, 2] * 4)

    def test_blocks_rest_between_them_and_record_the_order(self):
        set_schedule(self.plan, blocks=2, shuffle=True, block_rest_s=1)
        s = Session(self.plan, self.root, seed=11)
        progress = s.progress()
        self.assertEqual((progress["block"], progress["blocks"], progress["trial"], progress["total"]), (1, 2, 1, 6))
        self.assertGreater(progress["remaining_s"], 6)
        phases = []
        while not s.done:
            s.advance(s.next_tick())
            if s.phase not in phases[-1:]:
                phases.append(s.phase)
            if s.index == 3 and s.progress()["trial"] == 1:
                self.assertEqual(s.progress()["block"], 2)
        self.assertEqual(phases.count("block_rest"), 1)
        self.assertEqual([a["block"] for a in s.attempts], [1, 1, 1, 2, 2, 2])
        self.assertEqual(s.summary["valid_trials"], 6)
        snapshot = json.loads((s.directory / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(snapshot["schedule"]["seed"], 11)
        self.assertEqual(snapshot["schedule"]["order"], [[b, i + 1] for b, i in expand(self.plan, 11)])
        starts = [e for e in events(s.directory) if e["event"] == "trial_start"]
        self.assertEqual([[e["block"], e["item"]] for e in starts], snapshot["schedule"]["order"])

    def test_pause_after_the_signal_keeps_the_trial_and_moves_on(self):
        set_schedule(self.plan, blocks=2, block_rest_s=2)
        s = Session(self.plan, self.root)
        self.addCleanup(lambda: s.done or s.finish())
        while s.phase != "rest":
            s.advance(s.next_tick())
        s.pause()
        self.assertEqual(s.attempts[-1]["status"], "complete")
        s.resume()
        self.assertEqual((s.index, s.attempt, s.phase), (1, 1, "cue"))
        while s.phase != "block_rest":
            s.advance(s.next_tick())
        self.assertEqual(s.index, 2)
        s.pause()
        s.resume()
        self.assertEqual((s.index, s.progress()["block"]), (3, 2))
        while s.phase != "running":
            s.advance(s.next_tick())
        s.pause()
        self.assertEqual(s.attempts[-1]["status"], "interrupted")
        s.resume()
        self.assertEqual((s.index, s.attempt), (3, 2))
        run(s)
        self.assertEqual(s.summary["valid_trials"], 6)


class ArmTest(QtCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.plan = read_plan()
        self.plan["feedback"] = [{"id": "arm_command", "config": {"commands": "13.25=LEFT, 9.75=RIGHT"}}]

    def test_output_reports_every_outcome_without_raising(self):
        arm = ArmOutput("off", factory=FakeArm)
        self.assertEqual(arm.send("LEFT")[0], "not_sent")
        arm = ArmOutput("simulation", factory=FakeArm)
        self.assertEqual(arm.send(None)[0], "no_command")
        self.assertEqual(arm.send("LEFT"), ("sent", "左摆"))
        status, detail = arm.send("JUMP")
        self.assertEqual(status, "failed")
        self.assertIn("JUMP", detail)
        receiver = arm.receiver
        arm.hold()
        arm.close()
        self.assertEqual((receiver.moves, receiver.held, receiver.closed, arm.receiver), (["LEFT"], 1, True, None))
        with patch("bci.arm.simulation_ready", return_value=False), self.assertRaisesRegex(RuntimeError, "mujoco"):
            ArmOutput("simulation").prepare()

    def test_default_output_drives_the_existing_mujoco_receiver(self):
        physics = types.ModuleType("mujoco_arm.simulate")
        physics.PandaSimulation = FakePhysics.PandaSimulation
        FakePhysics.PandaSimulation.made.clear()
        with patch.dict(sys.modules, {"mujoco_arm.simulate": physics}), \
                patch("bci.arm.simulation_ready", return_value=True):
            sys.modules.pop("mujoco_arm.receiver", None)
            arm = ArmOutput("simulation")
            self.addCleanup(arm.close)
            arm.prepare()
            simulation = FakePhysics.PandaSimulation.made[0]
            self.assertFalse(simulation.scripted)
            self.assertTrue(simulation.viewer.is_running())
            self.assertEqual(arm.send("LEFT"), ("sent", "左摆"))
            self.assertEqual(simulation.controller.calls[-2:],
                             [("move", [25, -15, 15, -110, 8, 105, -25], 2.5), ("grip", .08)])
            deadline = time.monotonic() + 2
            while not simulation.viewer.synced and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(.01)
            self.assertGreater(simulation.elapsed, 0)
            self.assertEqual(arm.send("JUMP")[0], "failed")
            arm.hold()
            self.assertEqual(simulation.controller.calls[-1], ("hold",))
            arm.close()
            self.assertFalse(simulation.viewer.is_running())
        sys.modules.pop("mujoco_arm.receiver", None)

    @unittest.skipUnless(simulation_ready(), "需要安装 mujoco")
    def test_real_mujoco_reaches_each_pose_and_holds(self):
        from mujoco_arm.receiver import DEFAULT_ACTIONS
        arm = ArmOutput("simulation")
        self.addCleanup(arm.close)
        arm.prepare(show=False)
        for command in ("LEFT", "RIGHT", "HOME"):
            self.assertEqual(arm.send(command)[0], "sent")
            simulation = arm.receiver._simulation
            for _ in range(30):  # 3 s of physics, without waiting for the clock
                simulation.advance(.1)
            target = [float(v) for v in DEFAULT_ACTIONS[command][1].split(",")]
            reached = np.rad2deg(simulation.controller.joint_angles)
            self.assertLess(np.abs(reached - target).max(), 1, command)
        arm.send("LEFT")
        simulation.advance(.1)
        arm.hold()
        held = np.rad2deg(simulation.controller.joint_angles)
        for _ in range(10):
            simulation.advance(.1)
        self.assertLess(np.abs(np.rad2deg(simulation.controller.joint_angles) - held).max(), 1)

    def console(self, arm):
        ui = Console(self.plan, self.root, headless=True, fast=True)
        self.addCleanup(ui.close)
        ui.arm = arm
        return ui

    def complete(self, ui):
        for _ in range(300):
            if not ui.timer.isActive():
                break
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        self.assertEqual(ui.session.summary["status"], "complete")

    def test_decision_moves_the_simulated_arm_and_is_recorded(self):
        arm = ArmOutput("simulation", factory=FakeArm)
        ui = self.console(arm)
        ui.refresh_destination(ui.current_plan())
        self.assertIn("仿真机械臂", ui.destination.text())
        ui.button.click()
        self.complete(ui)
        self.assertEqual(arm.receiver.moves, ["LEFT"])
        self.assertEqual(arm.receiver.held, 0)  # the last move is allowed to finish
        self.assertIn("左摆", ui.result_info.text())
        output = [e for e in events(ui.session.directory) if e["event"] == "output"]
        self.assertEqual([(e["module"], e["status"], e["command"]) for e in output], [("arm_command", "sent", "LEFT")])
        snapshot = json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual((snapshot["external_output"], snapshot["devices"]), (True, {"arm": "simulation"}))

    def test_a_move_decided_on_the_last_window_stays_with_its_trial(self):
        # A step of 282 samples puts the confirming third window at the very end of each trial, so the
        # step that decides also ends the trial, and on the second trial ends the run.
        item = sources(self.plan)[0]
        set_sources(self.plan, [item, dict(item)])
        self.plan["step_s"] = 282 / 256
        arm = ArmOutput("simulation", factory=FakeArm)
        ui = self.console(arm)
        s = Session(self.plan, self.root, devices={"arm": "simulation"}, dispatch=ui.dispatch)
        while not s.done:
            if s.pending:
                s.pending.result(timeout=10)
            s.advance(s.next_tick())
        rows = events(s.directory)
        ends = [(e["execution"], e["window_end"]) for e in rows if e["event"] == "feedback"]
        self.assertEqual(ends, [(1, s.trials[0].sample_count), (2, s.trials[1].sample_count)])
        output = [(e["execution"], e["command"], e["status"]) for e in rows if e["event"] == "output"]
        self.assertEqual(output, [(1, "LEFT", "sent"), (2, "LEFT", "sent")])
        self.assertEqual(arm.receiver.moves, ["LEFT", "LEFT"])
        kinds = [e["event"] for e in rows if e["event"] in ("output", "trial_end")]
        self.assertEqual(kinds, ["output", "trial_end"] * 2)

    def test_a_run_that_fails_to_start_returns_to_the_plan_page(self):
        ui = self.console(ArmOutput("off", factory=FakeArm))
        broken = patch.object(Console, "setup_display", side_effect=ValueError("屏幕刷新率须高于最高刺激频率的两倍"))
        with broken:
            ui.start_experiment()  # the first run of a console, before the run page has shown any
        self.assertEqual((ui.session.summary["status"], ui.page, ui.state.text()), ("failed", "plan", "运行失败"))
        self.assertIn("刷新率", ui.path.text())
        ui.start_experiment()
        self.complete(ui)
        finished = ui.session
        self.assertEqual(ui.page, "run")
        with broken:
            ui.start_experiment()
        self.assertEqual((ui.session.summary["status"], ui.page), ("failed", "plan"))
        self.assertIs(ui.run_view.session, finished)  # the run page keeps the run it showed

    def test_pause_and_abort_stop_the_arm_where_it_is(self):
        arm = ArmOutput("simulation", factory=FakeArm)
        ui = self.console(arm)
        ui.start_experiment()
        for _ in range(300):
            if arm.receiver.moves:
                break
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        self.assertEqual((arm.receiver.moves, arm.receiver.held), (["LEFT"], 0))
        ui.operate("pause")
        self.assertEqual(arm.receiver.held, 1)
        ui.abort()
        self.assertEqual((ui.session.summary["status"], arm.receiver.held), ("stopped", 2))

    def test_a_failing_arm_never_stops_the_experiment(self):
        arm = ArmOutput("simulation", factory=lambda: FakeArm(broken=True))
        ui = self.console(arm)
        ui.start_experiment()
        self.complete(ui)
        self.assertEqual(ui.session.summary["valid_trials"], 1)
        self.assertIn("未执行", ui.run_view.values["arm"][1].text())
        output = [e for e in events(ui.session.directory) if e["event"] == "output"]
        self.assertEqual([e["status"] for e in output], ["failed"])

    def test_without_output_the_command_is_only_shown(self):
        ui = self.console(ArmOutput("off", factory=FakeArm))
        ui.button.click()
        self.complete(ui)
        self.assertIn("LEFT（未发送）", ui.result_info.text())
        self.assertFalse([e for e in events(ui.session.directory) if e["event"] == "output"])
        snapshot = json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf-8"))
        self.assertFalse(snapshot["external_output"])


class SaveTest(QtCase):
    def test_saving_waits_while_another_program_holds_the_file(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "plan.json"
            save_plan(read_plan(), path)
            swap, calls = Path.replace, []

            def busy(self, target):
                calls.append(target)
                if len(calls) < 3:
                    raise PermissionError(5, "Access is denied")
                return swap(self, target)

            plan = read_plan()
            plan["name"] = "改过"
            with patch.object(Path, "replace", busy), patch("bci.plans.time.sleep"):
                save_plan(plan, path)
            self.assertEqual((len(calls), read_plan(path)["name"]), (3, "改过"))
            self.assertEqual([f.name for f in Path(tmp).iterdir()], ["plan.json"])


class LocalSettingsTest(QtCase):
    def test_defaults_bad_values_and_recent_plans(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(read_local(root / "missing"), DEFAULTS)
            write_json(dict(display=dict(mode="huge", screen="DP-2"), recorder=dict(host="", port="x", rate=500),
                            arm="simulation", recent_plans=["a.json", 3]), root / "local.json")
            settings = read_local(root)
            self.assertEqual(settings["display"], dict(mode="window", screen="DP-2"))
            self.assertEqual(settings["recorder"], dict(DEFAULTS["recorder"], rate=500))
            self.assertEqual(settings["arm"], DEFAULTS["arm"])
            self.assertEqual(settings["recent_plans"], ["a.json"])
            for number in range(12):
                remember_plan(settings, f"plan{number}.json")
            remember_plan(settings, "plan3.json")
            self.assertEqual(settings["recent_plans"][:2], ["plan3.json", "plan11.json"])
            self.assertEqual(len(settings["recent_plans"]), 10)
            save_local(root, settings)
            self.assertEqual(read_local(root), settings)
            settings["recorder"]["port"] = 0
            with self.assertRaises(ValueError):
                save_local(root, settings)

    def test_device_settings_change_the_display_used_by_a_run(self):
        with TemporaryDirectory() as tmp:
            ui = Console(read_plan(), Path(tmp), headless=True, fast=True)
            self.addCleanup(ui.close)

            def turn_off(dialog):
                dialog.mode.setCurrentIndex(dialog.mode.findData("off"))
                dialog.port.setValue(9000)
                return True

            with patch("bci.app.DeviceSettings.exec", turn_off):
                ui.open_devices()
            self.assertEqual(read_local(Path(tmp))["display"]["mode"], "off")
            self.assertEqual(read_local(Path(tmp))["recorder"]["port"], 9000)
            self.assertTrue(ui.flicker_line.isHidden())
            ui.button.click()
            self.assertFalse(ui.show_participant)
            ui.button.click()


class RecorderCheckTest(QtCase):
    def check(self, port, seconds=.3):
        results = []
        check = RecorderCheck("127.0.0.1", port, 8, 250, seconds=seconds)
        self.addCleanup(check.deleteLater)
        check.finished.connect(results.append)
        check.start()
        deadline = time.monotonic() + 5
        while not results and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertEqual(len(results), 1)
        return results[0]

    def server(self, payload=b""):
        server = QTcpServer()
        self.addCleanup(server.close)
        self.assertTrue(server.listen(QHostAddress.SpecialAddress.LocalHost, 0))
        clients = []

        def accept():
            client = server.nextPendingConnection()
            clients.append(client)
            if payload:
                client.write(payload[:100])  # a frame split across two writes
                client.write(payload[100:])
                client.flush()
        server.newConnection.connect(accept)
        return server

    def test_frames_and_triggers_are_counted(self):
        frames = np.zeros(75, dtype=[("eeg", "<f4", (8,)), ("trigger", "<u4")])
        frames["trigger"][[4, 40]] = [1, 7]
        result = self.check(self.server(frames.tobytes()).serverPort())
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["frames"], result["triggers"]), (75, 2))
        self.assertIn("2 个事件码", result["message"])

    def test_silence_and_refusal_are_reported(self):
        result = self.check(self.server().serverPort())
        self.assertFalse(result["ok"])
        self.assertIn("没有收到数据", result["message"])
        closed = QTcpServer()
        closed.listen(QHostAddress.SpecialAddress.LocalHost, 0)
        port = closed.serverPort()
        closed.close()
        result = self.check(port)
        self.assertFalse(result["ok"])
        self.assertIn("Recorder", result["message"])


class HomeAndFileTest(QtCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def console(self, plan=None, path=None, page="home"):
        ui = Console(plan or read_plan(), self.root, headless=True, fast=True, plan_path=path, page=page)
        self.addCleanup(ui.close)
        return ui

    def test_home_lists_plans_and_opens_them(self):
        own = self.root / "plans" / "预实验.json"
        plan = read_plan(DEMO_PLAN)
        plan["name"] = "预实验"
        save_plan(plan, own)
        (self.root / "plans" / "broken.json").write_text("{", encoding="utf-8")
        elsewhere = self.root / "other" / "elsewhere.json"
        save_plan(dict(plan, name="别处的方案"), elsewhere)
        save_local(self.root, dict(read_local(self.root), recent_plans=[str(elsewhere), str(self.root / "gone.json")]))
        ui = self.console()
        self.assertEqual(ui.page, "home")
        names = [ui.home.plans.item(row, 0).text() for row in range(ui.home.plans.rowCount())]
        self.assertEqual(len(names), 3)  # templates are not tasks
        self.assertIn("预实验", names)
        self.assertIn("别处的方案", names)
        broken = names.index("broken")
        self.assertIn("无法读取", ui.home.plans.item(broken, 0).toolTip())
        ui.home.open_row(names.index("预实验"))
        self.assertEqual((ui.page, ui.plan_path, ui.title.text()), ("plan", own.resolve(), "预实验"))
        self.assertTrue(ui.sample_line.isVisibleTo(ui.form))
        ui.button.click()
        for _ in range(300):
            if not ui.timer.isActive():
                break
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        ui.home_button.click()
        self.assertEqual(ui.home.records.rowCount(), 1)
        self.assertEqual(ui.home.records.item(0, 2).text(), "试跑")

    def finish(self, ui):
        for _ in range(2000):
            if not ui.timer.isActive():
                break
            if ui.session.pending:
                ui.session.pending.result(timeout=10)
            ui.tick()
        self.assertTrue(ui.session.done)

    def task(self, name, source=DEMO_PLAN, **changes):
        plan = dict(read_plan(source), name=name, **changes)
        path = self.root / "plans" / f"{name}.json"
        save_plan(plan, path)
        return path.resolve()

    def test_template_becomes_a_task_when_it_is_saved(self):
        ui = self.console()
        self.assertEqual((ui.home.plans.rowCount(), ui.home.list.currentIndex()), (0, 1))
        self.assertTrue(ui.home.detail.isHidden())
        ui.show()
        ui.home.create.click()
        self.assertTrue(ui.home.templates.isVisible())
        self.assertEqual(len(ui.home.templates.items), len(TEMPLATES))
        self.assertFalse(any(item.view.pixmap().isNull() for item in ui.home.templates.items))
        QTest.keyClick(ui.home.templates, Qt.Key.Key_Return)
        self.assertFalse(ui.home.templates.isVisible())
        self.assertEqual((ui.page, ui.plan_path, ui.plan["name"]), ("plan", None, "未命名 SSVEP 任务"))
        self.assertIn("从模板新建", ui.place.text())
        self.assertEqual(ui.name_edit.selectedText(), "未命名 SSVEP 任务")
        ui.save()  # without a name nothing is written
        self.assertFalse((self.root / "plans").exists())
        self.assertIn("起个名字", ui.path.text())
        for number, file in ((1, "新任务_一.json"), (2, "新任务_一 (2).json")):
            if number == 2:
                ui.home.template_requested.emit(0)
            ui.name_edit.setText("新任务/一")
            ui.name_edit.textEdited.emit("新任务/一")
            ui.save()
            path = self.root / "plans" / file
            self.assertEqual((ui.plan_path, ui.plan["name"], ui.dirty), (path.resolve(), "新任务/一", False))
            self.assertEqual(read_plan(path)["trials"], read_plan(TEMPLATES[0][2])["trials"])
        ui.go_home()
        self.assertEqual(ui.home.plans.rowCount(), 2)

    def test_every_template_can_be_opened_and_tried(self):
        ui = self.console()
        for index, (_, _, _, name) in enumerate(TEMPLATES):
            with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
                ui.home.template_requested.emit(index)
            self.assertEqual(ui.plan["name"], name)
            ui.button.click()
            self.finish(ui)
            self.assertEqual(ui.session.summary["status"], "complete")

    def test_unsaved_work_is_not_left_behind_silently(self):
        path = self.task("预实验")
        ui = self.console(read_plan(path), path, page="plan")

        def answer(role):
            def run(box):
                button = next(b for b in box.buttons() if box.buttonRole(b) == role)
                button.click()
            return patch.object(QMessageBox, "exec", run)

        ui.blocks_spin.setValue(3)
        with answer(QMessageBox.ButtonRole.RejectRole):
            ui.go_home()
        self.assertEqual((ui.page, ui.dirty), ("plan", True))
        with answer(QMessageBox.ButtonRole.DestructiveRole):
            ui.go_home()
        self.assertEqual((ui.page, ui.dirty, schedule(ui.plan)["blocks"]), ("home", False, 1))
        ui.home.open_row(0)
        ui.blocks_spin.setValue(4)
        ui.open_analysis()  # from the records window
        with answer(QMessageBox.ButtonRole.DestructiveRole):
            ui.go_home()
        self.assertEqual((ui.page, ui.dirty, schedule(ui.plan)["blocks"]), ("home", False, 1))
        ui.home.open_row(0)
        ui.blocks_spin.setValue(2)
        with answer(QMessageBox.ButtonRole.AcceptRole):
            ui.go_home()
        self.assertEqual((ui.page, schedule(read_plan(path))["blocks"]), ("home", 2))

    def test_unnamed_task_survives_the_analysis_page_and_closing(self):
        ui = self.console()
        ui.home.template_requested.emit(0)
        ui.blocks_spin.setValue(3)
        ui.open_analysis()
        self.assertEqual(ui.analysis_back.text(), "返回任务")
        ui.analysis_back.click()
        self.assertEqual((ui.page, ui.dirty, schedule(ui.current_plan())["blocks"]), ("plan", True, 3))

        def answer(role):
            return patch.object(QMessageBox, "exec", lambda box: next(
                b for b in box.buttons() if box.buttonRole(b) == role).click())

        ui.open_analysis()
        with answer(QMessageBox.ButtonRole.AcceptRole):
            ui.go_home()  # it needs a name, so its page opens
        self.assertEqual((ui.page, ui.dirty), ("plan", True))
        ui.headless = False  # a batch run never asks
        ui.show()
        with answer(QMessageBox.ButtonRole.RejectRole):
            self.assertFalse(ui.close())
        self.assertTrue(ui.isVisible())
        with answer(QMessageBox.ButtonRole.DestructiveRole):
            self.assertTrue(ui.close())
        ui.headless = True
        self.assertEqual(schedule(ui.current_plan())["blocks"], 3)

    def test_analysis_returns_to_a_finished_run(self):
        path = self.task("预实验")
        ui = self.console(read_plan(path), path, page="plan")
        ui.start("experiment", ui.current_plan(), "S01")
        self.finish(ui)
        ui.open_analysis()
        ui.open_analysis()  # opening it again keeps the way back
        ui.analysis_back.click()
        self.assertEqual((ui.page, ui.next_button.isHidden()), ("run", False))
        ui.back_to_plan()
        ui.go_home()
        ui.open_analysis()
        self.assertEqual(ui.analysis_back.text(), "首页")
        ui.analysis_back.click()
        self.assertEqual(ui.page, "home")

    def test_task_results_come_from_complete_experiments(self):
        path, other = self.task("三目标"), self.task("没做过")
        ui = self.console(read_plan(path), path, page="plan")
        for mode, subject in (("trial", ""), ("experiment", "S01"), ("experiment", "S01"), ("experiment", "S02")):
            ui.start(mode, ui.current_plan(), subject)
            self.finish(ui)
            ui.back_to_plan()
        ui.start("experiment", ui.current_plan(), "S03")
        ui.stop()  # an early stop counts as an experiment but not as a finished participant
        ui.back_to_plan()
        ui.go_home()
        self.assertEqual([task.name for task in ui.home.tasks], ["三目标", "没做过"])  # latest first
        done, new = ui.home.tasks
        self.assertEqual((done.people, done.accuracy, [name for name, *_ in done.bars]), ("2 人", "100%", ["S01", "S02"]))
        self.assertTrue(done.last.startswith("今天"))
        self.assertEqual((new.people, new.accuracy, new.last, new.bars), ("0 人", "—", "还没做过", []))
        self.assertEqual(ui.home.detail_name.text(), "三目标")
        ui.home.analyse.click()
        self.assertEqual((ui.page, ui.analysis.plan.currentText()), ("analysis", "三目标"))
        self.assertEqual(ui.analysis.facts["accuracy"].text(), done.accuracy)
        ui.go_home()
        ui.home.plans.selectRow(1)
        self.assertEqual(ui.home.detail_name.text(), "没做过")
        self.assertTrue(ui.home.analyse.isHidden())
        with patch("bci.app.History") as browser:
            # Runs that start within the same second are listed in any order.
            ui.home.records.cellDoubleClicked.emit(ui.home.directories.index(str(ui.session.directory)), 0)
        self.assertEqual(browser.call_args.kwargs["selected"], ui.session.directory)
        with patch("bci.app.History") as browser:
            ui.home.history_requested.emit("")
        self.assertIsNone(browser.call_args.kwargs["selected"])  # the list, not the run that has just ended
        ui.open_analysis()
        ui.go_home()
        self.assertEqual(ui.home.detail_name.text(), "没做过")  # the chosen row stays
        self.assertTrue(other.is_file())

    def test_start_from_home(self):
        path = self.task("预实验")
        ui = self.console()
        with patch("bci.app.StartDialog.exec", return_value=False):
            ui.home.start_button.click()
        self.assertEqual(ui.page, "home")

        def name_it(dialog):
            dialog.subject.setText("S05")
            return True

        with patch("bci.app.StartDialog.exec", name_it):
            ui.home.start_button.click()
        self.assertEqual((ui.page, ui.plan_path), ("run", path))
        self.finish(ui)
        self.assertEqual(json.loads((ui.session.directory / "snapshot.json").read_text(encoding="utf-8"))["subject"], "S05")

    def test_status_strip(self):
        ui = self.console()
        cells = ui.home.cells
        self.assertEqual({key: cell.state for key, cell in cells.items() if key != "data"},
                         {"screen": "ok", "arm": "none", "recorder": "none"})
        closed = QTcpServer()
        closed.listen(QHostAddress.SpecialAddress.LocalHost, 0)
        ui.local["recorder"]["port"] = closed.serverPort()
        closed.close()
        cells["recorder"].action.click()
        self.assertIn("正在检查", cells["recorder"].value.text())
        deadline = time.monotonic() + 5
        while ui.recorder_check and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.005)
        self.assertEqual((cells["recorder"].state, cells["recorder"].action.text()), ("warn", "重新检查"))
        with patch("bci.app.shutil.disk_usage", return_value=SimpleNamespace(free=2.1e9)):
            ui.refresh_status()
        self.assertEqual(cells["data"].state, "warn")
        self.assertIn("2.1 GB", cells["data"].value.text())
        self.assertIn("2 项", ui.home.attention.text())

    def test_dates_and_manual(self):
        today = datetime(2026, 1, 2, 9, 0)
        self.assertEqual([when(d, today) for d in ("2026-01-02 08:30:00", "2026-01-01 23:59:00", "2025-12-30 10:00:00", "")],
                         ["今天 08:30", "昨天 23:59", "2025-12-30 10:00", "—"])
        (self.root / "使用手册.pdf").write_bytes(b"%PDF")
        self.assertEqual(find_manual(self.root / "app/bci"), self.root / "使用手册.pdf")
        self.assertIsNone(find_manual(Path("Z:/bci")))  # few parent folders

    def test_plan_page_schedule_controls_write_the_plan(self):
        ui = self.console(read_plan(DEMO_PLAN), DEMO_PLAN, page="plan")
        self.assertTrue(ui.block_rest_line.isHidden())
        ui.blocks_spin.setValue(3)
        self.assertFalse(ui.block_rest_line.isHidden())
        ui.shuffle.setChecked(True)
        ui.block_rest.control.setText("30")
        ui.block_rest.control.editingFinished.emit()
        self.assertTrue(ui.dirty)
        self.assertEqual(ui.current_plan()["schedule"], dict(blocks=3, shuffle=True, block_rest_s=30))
        self.assertEqual(ui.total.text(), "9 个试次，每组随机顺序")
        facts = dict(ui.experiment_facts(ui.current_plan()))
        self.assertEqual(facts["试次"], "3 个 × 3 组 = 9 个，每组随机顺序")
        self.assertEqual(facts["组间休息"], "30 秒")
        with patch("bci.app.QMessageBox.information") as told:
            index = ui.paradigms.count() - 1
            ui.paradigms.setCurrentIndex(index)
            ui.paradigms.activated.emit(index)
            told.assert_called_once()
        self.assertEqual(ui.current_plan()["paradigm"]["id"], "ssvep_selection")

    def test_a_plan_edited_elsewhere_is_reloaded(self):
        path = self.root / "plans" / "code.json"
        plan = read_plan()
        save_plan(plan, path)
        ui = self.console(read_plan(path), path, page="plan")
        self.assertIn(str(path.resolve()), ui.watcher.files())
        changed = read_plan(path)
        changed["window_s"] = 1.5
        save_plan(changed, path)
        deadline = time.monotonic() + 5
        while ui.current_plan()["window_s"] != 1.5 and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertEqual(ui.current_plan()["window_s"], 1.5)
        self.assertFalse(ui.dirty)
        self.assertIn("外部修改", ui.path.text())
        ui.timing["step_s"].control.setText("0.5")
        ui.timing["step_s"].control.editingFinished.emit()
        changed["window_s"] = 1.0
        save_plan(changed, path)
        with patch("bci.app.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as asked:
            ui.reload_from_disk(str(path))
            asked.assert_called_once()
        self.assertEqual((ui.current_plan()["window_s"], ui.current_plan()["step_s"]), (1.5, .5))
        ui.load(read_plan(path), path)
        ui.button.click()
        changed["window_s"] = 2.0
        save_plan(changed, path)
        ui.reload_from_disk(str(path))
        self.assertTrue(ui.pending_reload)
        self.assertEqual(ui.session.plan["window_s"], 1.0)
        ui.button.click()
        deadline = time.monotonic() + 5
        while ui.current_plan()["window_s"] != 2.0 and time.monotonic() < deadline:
            self.app.processEvents()
        self.assertEqual(ui.current_plan()["window_s"], 2.0)
