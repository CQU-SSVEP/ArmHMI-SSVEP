"""Exercise the same extension points that student modules use. Offline only."""
from importlib import invalidate_caches
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Timer
import unittest
from unittest.mock import Mock, patch

import numpy as np

import bci
from bci.modules import KINDS, ROOT, Prediction, Registry, SignalInfo
from bci.new_module import generate
from bci.plans import read_plan
from bci.session import Session, infer, preflight


def load_tests(loader, tests, pattern):
    """Include each installed module's tests in the normal suite."""
    for kind in KINDS:
        for path in sorted((ROOT / kind).glob("*/test_replay.py")):
            tests.addTests(loader.loadTestsFromName(f"bci.{kind}.{path.parent.name}.test_replay"))
    return tests


class ModuleTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for kind in KINDS:
            (self.root / kind).mkdir()
        self.enterContext(patch("bci.modules.ROOT", self.root))
        self.enterContext(patch("bci.new_module.ROOT", self.root))
        self.enterContext(patch.object(bci, "__path__", [str(self.root), *bci.__path__]))
        self.info = SignalInfo(256., ("Oz",), "uV", (9.75, 13.25))

    def make(self, kind, name):
        path = generate(kind, name)
        self.addCleanup(sys.modules.pop, f"bci.{kind}.{name}.module", None)
        invalidate_caches()
        return path

    def test_scaffolds_run_together_without_registration(self):
        plan = read_plan()
        for kind in KINDS:
            folder = self.make(kind, "fixture_" + kind)
            example = read_plan(folder / "example.json")
            key = kind.removesuffix("s") if kind != "feedback" else kind
            plan[key] = example[key]
            self.assertTrue((folder / "test_replay.py").is_file())
        plan["algorithm"]["config"]["min_share"] = 0
        session = Session(plan, self.root / "runs")
        self.addCleanup(session.finish)
        for _ in range(100):
            if session.done:
                break
            if session.pending:
                session.pending.result(timeout=10)
            session.advance(session.next_tick())
        self.assertTrue(session.done)
        self.assertEqual(session.summary["windows"], 9)
        self.assertEqual(session.summary["feedback"], 9)
        self.assertTrue((session.directory / "fixture_feedback.wav").is_file())
        snapshot = json.loads((session.directory / "snapshot.json").read_text(encoding="utf-8"))
        self.assertEqual(set(snapshot["modules"]), {f"{k}/fixture_{k}" for k in KINDS})
        self.assertFalse(snapshot["external_output"])

    def test_algorithm_template_on_known_signal_and_silence(self):
        self.make("algorithms", "fixture_spectrum")
        algorithm = Registry().create("algorithms", {"id": "fixture_spectrum",
                                                     "config": {"window_s": 2}}, self.info)
        window = np.sin(2*np.pi*13.25*np.arange(512)/256)[:, None]
        result = algorithm.predict(window)
        self.assertIsInstance(result, Prediction)
        self.assertEqual(result.decision, 13.25)
        self.assertIsNone(algorithm.predict(np.zeros_like(window)).decision)

    def test_discovery_is_lazy_and_bad_modules_are_isolated(self):
        folder = self.make("algorithms", "fixture_missing")
        (folder / "module.py").write_text("import missing_bci_fixture_dependency", encoding="utf-8")
        bad = self.make("feedback", "fixture_bad")
        (bad / "module.json").write_text("{}", encoding="utf-8")
        self.make("feedback", "fixture_good")
        with patch("bci.modules.import_module", side_effect=AssertionError("eager import")):
            registry = Registry()
        self.assertIn("fixture_bad", registry.errors[0])
        self.assertNotIn(("feedback", "fixture_bad"), registry.entries)
        with self.assertRaisesRegex(RuntimeError, "fixture_missing.*missing_bci_fixture_dependency"):
            registry.create("algorithms", {"id": "fixture_missing"}, self.info)
        self.assertTrue(callable(registry.create("feedback", {"id": "fixture_good"}, self.info)))

    def test_existing_files_and_invalid_identifiers_are_safe(self):
        folder = self.make("feedback", "fixture_existing")
        protected = folder / "module.py"
        protected.write_text("custom implementation", encoding="utf-8")
        for key in ("../escape", "class", "bad-name", "fixture_existing"):
            with self.assertRaises(ValueError):
                generate("feedback", key)
        self.assertEqual(protected.read_text(encoding="utf-8"), "custom implementation")

    def test_close_waits_for_inflight_retry(self):
        started, release = Event(), Event()
        calls = []

        class Slow:
            def __init__(self, index):
                self.index = index

            def predict(self, window):
                started.set()
                release.wait(timeout=3)
                calls.append(("prediction", self.index))
                return Prediction(None)

            def close(self):
                calls.append(("close", self.index))

        # Use the real module descriptions, replacing just the algorithm factory.
        with patch("bci.modules.ROOT", ROOT):
            registry = Registry()
        create = registry.create
        indices = iter([1, 2])
        registry.create = lambda k, spec, info: Slow(next(indices)) if k == "algorithms" else create(k, spec, info)
        session = Session(read_plan(), self.root / "retry", registry)
        self.addCleanup(session.finish)
        self.addCleanup(release.set)
        session.redo()
        self.assertEqual(calls, [("close", 1)])
        session.advance(550)
        self.assertTrue(started.wait(timeout=3))
        Timer(.05, release.set).start()
        session.finish()
        self.assertEqual(calls, [("close", 1), ("prediction", 2), ("close", 2)])

    def test_busy_legacy_model_is_released_after_its_last_prediction(self):
        started, release = Event(), Event()
        old, replacement = Mock(spec=["predict", "close"]), Mock(spec=["predict", "close"])

        def delayed(window):
            started.set()
            release.wait(timeout=5)
            return Prediction(1)

        old.predict.side_effect = delayed
        with patch("bci.modules.ROOT", ROOT), patch("bci.algorithms.fbscca.module.create",
                                                    side_effect=[old, replacement]):
            session = Session(read_plan(), self.root / "detached")
            self.addCleanup(session.finish)
            self.addCleanup(release.set)
            session.advance(550)
            self.assertTrue(started.wait(timeout=3))
            pending = session.pending
            session.redo()
            old.close.assert_not_called()
            release.set()
            pending.result(timeout=5)
            session.advance(1)
            old.close.assert_called_once()
            replacement.close.assert_not_called()
            session.finish()
            old.close.assert_called_once()
            replacement.close.assert_called_once()

    def test_reset_follows_inflight_prediction_before_retry_and_resume(self):
        started, release = Event(), Event()
        calls = []

        class Model:
            def predict(self, window):
                started.set()
                release.wait(timeout=5)
                calls.append("predict")
                return Prediction(1)

            def reset_trial(self):
                calls.append("reset")

            def close(self):
                calls.append("close")

        with patch("bci.modules.ROOT", ROOT):
            registry = Registry()
        with patch("bci.algorithms.fbscca.module.create", return_value=Model()) as create:
            session = Session(read_plan(), self.root / "reuse", registry)
            self.addCleanup(session.finish)
            self.addCleanup(release.set)
            session.advance(550)
            self.assertTrue(started.wait(timeout=3))
            session.redo()
            session.advance(550)
            self.assertEqual(calls, [])
            release.set()
            session.pending.result(timeout=5)
            session.advance(551)
            self.assertEqual(len(session.windows), 1)
            session.pause()
            session.resume()
            session.advance(550)
            session.pending.result(timeout=5)
            session.finish()
            session.finish()
            create.assert_called_once()
        self.assertEqual(calls, ["predict", "reset", "predict", "reset", "predict", "close"])

    def test_channels_override_checks_the_same_feedback_as_the_console(self):
        plan = read_plan()
        plan["algorithm"] = dict(id="channel_rms")
        with patch("bci.modules.ROOT", ROOT):
            report = preflight(plan)
            session = Session(plan, self.root / "channels")
            self.addCleanup(session.finish)
        self.assertEqual(report["modules"], session.versions)
        self.assertNotIn("feedback/target_highlight", report["modules"])
        self.assertIn("feedback/audio_cue", report["modules"])
        self.assertEqual(len(plan["feedback"]), 2)

    def test_model_path_defaults_and_choice_checked_before_start(self):
        folder = self.make("algorithms", "fixture_model")
        registry = Registry()
        spec = registry.entries["algorithms", folder.name]
        spec["parameters"] = {
            "weights": dict(type="file", default="weights.bin"),
            "device": dict(type="choice", choices=["cpu", "cuda"], default="cpu"),
        }
        plan = read_plan()
        plan.update(paradigm=None, feedback=[], algorithm=dict(id=folder.name, config={}))
        with self.assertRaisesRegex(ValueError, "weights.bin"):
            Session(plan, self.root / "output", registry)
        self.assertFalse((self.root / "output").exists())
        (folder / "weights.bin").touch()
        with patch(f"bci.algorithms.{folder.name}.module.create") as create:
            report = preflight(plan, registry)
            config, info = create.call_args.args
            self.assertEqual(config["weights"], str(folder / "weights.bin"))
            self.assertEqual(config["device"], "cpu")
            self.assertEqual(report["parameters"]["algorithms/fixture_model"]["weights"], "weights.bin")
            self.assertEqual(plan["algorithm"]["config"], {})
            create.return_value.predict.assert_not_called()
            create.return_value.close.assert_called_once()
            plan["algorithm"]["config"]["device"] = "bad"
            with self.assertRaisesRegex(ValueError, "fixture_model.device"):
                preflight(plan, registry)
            create.assert_called_once()

    def test_preflight_closes_earlier_modules_on_failed_creation(self):
        with patch("bci.modules.ROOT", ROOT):
            registry = Registry()
        model = Mock()
        with patch("bci.algorithms.fbscca.module.create", return_value=model), patch(
                "bci.feedback.audio_cue.module.create", side_effect=ImportError("missing_package")):
            for action in (lambda: preflight(read_plan(), registry),
                           lambda: Session(read_plan(), self.root / "output", registry)):
                with self.assertRaisesRegex(RuntimeError, "audio_cue.*missing_package"):
                    action()
        model.predict.assert_not_called()
        self.assertEqual(model.close.call_count, 2)
        self.assertFalse((self.root / "output").exists())

    def test_malformed_parameters_are_isolated_and_invalid_values_cannot_start(self):
        folder = self.make("algorithms", "fixture_fields")
        manifest = folder / "module.json"
        spec = json.loads(manifest.read_text(encoding="utf-8"))
        for field in (dict(type="choice", default="a"), dict(type="float", default=2, max=1),
                      dict(type="int", default=True), dict(type="missing", default=0)):
            spec["parameters"] = {"bad": field}
            manifest.write_text(json.dumps(spec), encoding="utf-8")
            registry = Registry()
            self.assertNotIn(("algorithms", folder.name), registry.entries)
            self.assertIn(folder.name, registry.errors[0])
        with patch("bci.modules.ROOT", ROOT):
            registry = Registry()
        for bad in [0, True, 1.5, "3"]:
            plan = read_plan()
            plan["algorithm"]["config"]["confirmations"] = bad
            with self.assertRaisesRegex(ValueError, "confirmations"):
                preflight(plan, registry)

    def test_bad_entry_and_return_type_have_actionable_errors(self):
        folder = self.make("algorithms", "fixture_invalid")
        (folder / "module.py").write_text("def create(config, info): return object()", encoding="utf-8")
        with self.assertRaisesRegex(TypeError, "fixture_invalid.*predict"):
            Registry().create("algorithms", {"id": "fixture_invalid"}, self.info)

        class BadAlgorithm:
            def predict(self, window):
                return 0

        with self.assertRaisesRegex(TypeError, "Prediction"):
            infer(BadAlgorithm(), np.zeros((512, 1)))
