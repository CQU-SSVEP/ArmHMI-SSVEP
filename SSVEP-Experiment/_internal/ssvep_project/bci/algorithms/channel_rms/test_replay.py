import unittest

import numpy as np

from .module import create


class ChannelRMSTest(unittest.TestCase):
    def test_each_channel_has_its_own_output(self):
        result = create({}, None).predict(np.array([[0, -3, 1000], [0, 3, -1000]], dtype=np.int16))
        self.assertEqual(result.value, [0., 3., 1000.])
        self.assertEqual(result.value, result.decision)

    def test_optional_centering_keeps_input_unchanged(self):
        window = np.array([[1, 5], [3, 5]], dtype=np.int16)
        result = create({"remove_mean": True}, None).predict(window)
        self.assertEqual(result.value, [1., 0.])
        np.testing.assert_array_equal(window, [[1, 5], [3, 5]])
