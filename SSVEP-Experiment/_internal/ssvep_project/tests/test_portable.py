"""Move folders between isolated roots, including declared files and old JSON plans."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from bci.app import Console
from bci.modules import Registry
from bci.plans import read_plan, save_plan, SIMULATED_PLAN, set_sources
from bci.portable import export_plan
from bci.session import preflight, Session
from bci.transfer_ui import ExportDialog
from tests.qt_case import QtCase


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


class PortableTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a, self.b = self.root / "个人", self.root / "公共"
        self.a.mkdir()
        self.plan = read_plan(SIMULATED_PLAN)
        self.registry = Registry()
        self.algorithm = self.registry.entries["algorithms", "channel_rms"]
        self.model = self.a / "参数.bin"
        self.model.write_bytes(b"weights")
        self.algorithm["parameters"]["weights"] = dict(type="file", default=str(self.model))
        self.asset = self.a / "提示.txt"
        self.asset.write_text("hello", encoding="utf-8")
        output = self.registry.entries["feedback", "value_summary"]
        output["parameters"]["text"] = dict(type="file", default=str(self.asset))

    def transfer(self):
        path = export_plan(self.plan, self.a / "目录", self.registry)
        self.assertNotIn(self.a.name, path.read_text(encoding="utf-8"))
        copytree(path.parent, self.b)
        self.a.rename(self.root / "已断开")
        return read_plan(self.b)

    def test_defaults_and_files_survive_move_and_reexport(self):
        original = deepcopy(self.plan)
        before = preflight(self.plan, self.registry)
        plan = self.transfer()
        self.assertEqual(self.plan, original)
        saved = load(self.b / "experiment.json")
        self.assertEqual(saved["algorithm"]["config"]["weights"], "@plan/models/参数.bin")
        self.assertEqual(saved["feedback"][0]["config"]["text"], "@plan/assets/提示.txt")
        self.assertEqual(saved["saved_with"], before["provenance"])
        self.assertEqual(saved["saved_with"]["files"]["algorithms/channel_rms.weights"]["sha256"],
                         hashlib.sha256(b"weights").hexdigest())
        self.algorithm["parameters"]["remove_mean"]["default"] = True
        with patch("bci.algorithms.channel_rms.module.create") as create:
            after = preflight(plan, self.registry)
        self.assertEqual(create.call_args.args[0]["weights"], str(self.b / "models" / self.model.name))
        self.assertFalse(create.call_args.args[0]["remove_mean"])
        self.assertEqual(after["provenance"], before["provenance"])
        self.assertEqual(after["warnings"], [])
        self.assertEqual(load(export_plan(plan, self.root / "third", self.registry)), saved)
        save_plan(plan, self.b / "edit.json")
        self.assertEqual(load(self.b / "edit.json"), saved)

    def test_version_and_content_drift_are_visible_in_snapshot(self):
        plan = self.transfer()
        self.algorithm["version"] = "9.0"
        plan["saved_with"]["platform"] = "0.1"
        (self.b / "models" / self.model.name).write_bytes(b"changed")
        report = preflight(plan, self.registry)
        notes = " ".join(report["warnings"])
        for word in ("9.0", "0.1", "weights"):
            self.assertIn(word, notes)
        session = Session(plan, self.root / "runs", self.registry)
        session.finish()
        snapshot = load(session.directory / "snapshot.json")
        self.assertEqual(snapshot["warnings"], report["warnings"])
        self.assertEqual(snapshot["provenance"], report["provenance"])
        self.assertNotEqual(snapshot["provenance"]["revision"], plan["saved_with"]["revision"])
        self.assertEqual(snapshot["plan"]["saved_with"], plan["saved_with"])
        self.assertEqual(snapshot["modules"], snapshot["provenance"]["modules"])

    def test_parameter_changes_and_missing_files(self):
        plan = self.transfer()
        plan["step_s"] = .125
        self.assertTrue(preflight(plan, self.registry)["warnings"])
        (self.b / "assets" / self.asset.name).rename(self.b / "moved.txt")
        with self.assertRaisesRegex(ValueError, "value_summary.text"):
            Session(plan, self.root / "runs", self.registry)
        self.assertFalse((self.root / "runs").exists())
        with self.assertRaises(ValueError):
            export_plan(plan, self.root / "bad", self.registry)
        self.assertFalse((self.root / "bad").exists())
        with self.assertRaisesRegex(ValueError, "未找到模块"):
            preflight(dict(plan, algorithm=dict(id="not_installed")), self.registry)

    def test_override_uses_same_feedback_at_export_and_runtime(self):
        plan = read_plan()
        plan["algorithm"] = {"id": "channel_rms", "config": {"comment": "@plan/literal"}}
        migrated = read_plan(export_plan(plan, self.b))
        report = preflight(migrated)
        self.assertEqual(migrated["algorithm"]["config"]["comment"], "@plan/literal")
        self.assertNotIn("feedback/target_highlight", report["modules"])
        self.assertEqual(report["warnings"], [])

    def test_markers_and_source_plan_remain_independent(self):
        registry = Registry()
        spec = registry.entries["paradigms", "ssvep_selection"]
        spec["markers"] = {"onset": dict(code=5, label="original")}
        plan = read_plan()
        path = export_plan(plan, self.b, registry)
        spec["markers"]["onset"]["code"] = 9
        self.assertNotIn("markers", plan)
        self.assertEqual(preflight(read_plan(path), registry)["markers"]["onset"]["code"], 5)
        self.assertEqual(preflight(plan, registry)["markers"]["onset"]["code"], 9)

    def test_same_filename_different_files_do_not_collide(self):
        other = self.a / "other" / self.model.name
        other.parent.mkdir()
        other.write_bytes(b"second")
        self.algorithm["parameters"]["second"] = dict(type="file", default=str(other))
        plan = self.transfer()
        cfg = plan["algorithm"]["config"]
        self.assertEqual(Path(cfg["weights"]).read_bytes(), b"weights")
        self.assertEqual(Path(cfg["second"]).read_bytes(), b"second")
        self.assertEqual(preflight(plan, self.registry)["warnings"], [])

    def test_external_signals_are_opt_in_and_deduplicated(self):
        plan = read_plan()
        signal = self.a / "external.mat"
        copyfile(plan["source"]["file"], signal)
        set_sources(plan, [dict(file=str(signal), trial=i) for i in [1, 2]])
        path = export_plan(plan, self.a / "without")
        self.assertFalse((path.parent / "signals").exists())
        self.assertEqual(load(path)["trials"][1]["file"], "signals/external.mat")
        with self.assertRaisesRegex(ValueError, "external.mat"):
            read_plan(path)
        with self.assertRaises(FileExistsError):
            export_plan(plan, path.parent, include_signals=True)
        path = export_plan(plan, self.b, include_signals=True)
        self.assertEqual(len(list((self.b / "signals").iterdir())), 1)
        self.a.rename(self.root / "已断开")
        self.assertEqual(preflight(read_plan(path))["trials"], 2)

    def test_module_relative_legacy_and_explicit_plan_paths(self):
        legacy = self.a / "legacy.json"
        save_plan(self.plan, legacy)
        self.assertEqual(read_plan(legacy), self.plan)
        with patch("bci.modules.ROOT", self.a):
            folder = self.a / "algorithms" / "channel_rms"
            folder.mkdir(parents=True)
            copyfile(self.model, folder / "weights.bin")
            self.plan["algorithm"]["config"]["weights"] = "weights.bin"
            path = export_plan(self.plan, self.b, self.registry)
            self.assertEqual(load(path)["algorithm"]["config"]["weights"], "@plan/models/weights.bin")
        data = load(path)
        data["algorithm"]["config"]["weights"] = "@plan/../private"
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "方案目录"):
            read_plan(path)


class TransferControls(QtCase):
    def test_reselect_changed_model_in_preflight(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            ui = Console(read_plan(SIMULATED_PLAN), root, headless=True, fast=True)
            self.addCleanup(ui.close)
            model = root / "weights.bin"
            model.write_bytes(b"original")
            spec = ui.registry.entries["algorithms", "channel_rms"]
            spec["parameters"]["weights"] = dict(type="file", default=str(model))
            path = export_plan(ui.current_plan(), root / "bundle", ui.registry)
            ui.open_path(path)
            packaged = root / "bundle" / "models" / model.name
            packaged.rename(root / "old.bin")
            model.write_bytes(b"new")
            with patch("bci.transfer_ui.QFileDialog.getOpenFileName", return_value=(str(model), "")), \
                    patch("bci.app.show_check") as show:
                ui.check_plan()
            self.assertTrue(ui.dirty)
            self.assertIn("weights", " ".join(show.call_args.args[0]["warnings"]))
            self.assertEqual(ui.current_plan()["algorithm"]["config"]["weights"], str(model))

    def test_export_open_and_relocate_without_modifying_original(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            plan = read_plan()
            external = root / "external.mat"
            copyfile(plan["source"]["file"], external)
            plan["source"]["file"] = str(external)
            ui = Console(plan, root, headless=True, fast=True)
            self.addCleanup(ui.close)
            dialog = ExportDialog(ui.current_plan(), ui)
            self.assertFalse(dialog.include.isChecked())
            dialog.name.setText("试跑")
            dialog.export()
            saved = dialog.path.read_bytes()
            ui.load(read_plan(SIMULATED_PLAN))
            with patch("bci.transfer_ui.QFileDialog.getOpenFileName", return_value=("", "")):
                ui.open_path(dialog.path)
            self.assertTrue(ui.simulated)
            with patch("bci.transfer_ui.QFileDialog.getOpenFileName", return_value=(str(external), "")):
                ui.open_path(dialog.path.parent)
            self.assertTrue(ui.dirty)
            self.assertEqual(ui.current_plan()["source"]["file"], str(external))
            with patch("bci.app.show_check") as show:
                ui.check_plan()
            self.assertEqual(show.call_args.args[0]["warnings"], [])
            self.assertEqual(dialog.path.read_bytes(), saved)
