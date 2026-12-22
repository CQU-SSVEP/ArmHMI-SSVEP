"""The example's timing, balance and codes. No decoder is involved."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from bci.plans import read_plan
from bci.session import Session


class ImageryReplay(unittest.TestCase):
    def test_example(self):
        plan = read_plan(Path(__file__).with_name("example.json"))
        with TemporaryDirectory() as output:
            session = Session(plan, output, seed=1)
            try:
                self.assertEqual(session.cue, round((1.5 + .3 + 1.5) * 250))
                while not session.done:
                    session.advance(session.next_tick())
            finally:
                session.finish()
            self.assertEqual((session.summary["valid_trials"], session.summary["samples"]), (40, 40000))
            names = [row["target"] for row in session.attempts]
            for block in (names[:20], names[20:]):
                self.assertEqual(Counter(block), dict.fromkeys(("左手", "右手", "双脚", "静息"), 5))
            self.assertNotEqual(names[:20], names[20:])
            lines = (session.directory / "events.jsonl").read_text(encoding="utf-8").splitlines()
            marks = [row for row in map(json.loads, lines) if row["event"] == "marker"]
            self.assertEqual(len(marks), 160)
            codes = {"左手": 11, "右手": 12, "双脚": 13, "静息": 14}
            shown = [(row["code"], row["sample"]) for row in marks if row["name"] in codes]
            self.assertEqual(shown, [(codes[name], 1000 * i) for i, name in enumerate(names)])
