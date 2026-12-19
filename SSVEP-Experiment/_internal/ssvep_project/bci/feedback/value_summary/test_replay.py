import unittest

from .module import create


class SummaryTest(unittest.TestCase):
    def test_text_zero_and_signed_vectors(self):
        preview = create({}, None)
        self.assertIn("第 2 维", preview([1., -2.], None)["text"])
        self.assertIn("0", preview(0, None)["text"])
        self.assertIn("静息", preview("静息", None)["text"])

    def test_precision_changes_text_only(self):
        values = [0.123456]
        preview = create({"precision": 2}, None)
        self.assertTrue(preview(values, None)["text"].endswith("0.12"))
        self.assertEqual(values, [0.123456])
