import unittest

from .module import create, parse


class ArmCommandTest(unittest.TestCase):
    def test_frequencies_and_class_names_map_to_commands(self):
        preview = create({"commands": "13.25=left, 12.25=RIGHT；静息=HOME"}, None)
        self.assertEqual(preview(13.25, None), {"kind": "arm", "command": "LEFT", "decision": 13.25})
        self.assertEqual(preview(12.250000001, None)["command"], "RIGHT")
        self.assertEqual(preview("静息", None)["command"], "HOME")

    def test_unmapped_decision_gives_no_command(self):
        self.assertIsNone(create({}, None)(10.75, None)["command"])
        self.assertIsNone(create({}, None)(True, None)["command"])

    def test_bad_text_is_rejected_before_a_run(self):
        for text in ("", "13.25", "13.25=", "13.25=左", "1=LEFT, 1.0=RIGHT"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse(text)
