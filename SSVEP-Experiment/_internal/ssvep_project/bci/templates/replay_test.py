"""替换示例实现后，请按本模块的预期行为更新断言。"""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bci.plans import read_plan
from bci.session import Session


class ModuleReplay(unittest.TestCase):
    def test_replay(self):
        folder = Path(__file__).parent
        plan = read_plan(folder / "example.json")
        with TemporaryDirectory() as output:
            session = Session(plan, output)
            try:
                while not session.done:
                    if session.pending:
                        session.pending.result(timeout=10)
                    session.advance(session.next_tick())
            finally:
                session.finish()
            self.assertIn(f"{folder.parent.name}/{folder.name}", session.versions)
            self.assertEqual(session.summary["valid_trials"], 1)
            self.assertEqual(session.summary["samples"], 1114)
            self.assertEqual(session.windows[0]["start"], 38)
            self.assertEqual(session.windows[0]["end"], 550)
            # MODULE_ASSERTIONS
