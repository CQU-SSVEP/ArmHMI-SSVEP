"""Exercise the same extension points that student modules use. Offline only."""
from importlib import invalidate_caches
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event, Timer
import unittest
from unittest.mock import patch

import numpy as np

import bci
from bci.modules import KINDS, ROOT, Prediction, Registry, SignalInfo
from bci.new_module import generate
from bci.plans import read_plan
from bci.session import Session, infer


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
            def predict(self, window):
                started.set()
                release.wait(timeout=3)
                calls.append("prediction")
                return Prediction(None)

            def close(self):
                calls.append("close")

        # Use the real module descriptions, replacing just the algorithm factory.
        with patch("bci.modules.ROOT", ROOT):
            registry = Registry()
        create = registry.create
        registry.create = lambda k, spec, info: Slow() if k == "algorithms" else create(k, spec, info)
        session = Session(read_plan(), self.root / "retry", registry)
        self.addCleanup(session.finish)
        self.addCleanup(release.set)
        session.redo()
        session.advance(550)
        self.assertTrue(started.wait(timeout=3))
        Timer(.05, release.set).start()
        session.finish()
        self.assertEqual(calls, ["prediction", "close", "close"])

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
