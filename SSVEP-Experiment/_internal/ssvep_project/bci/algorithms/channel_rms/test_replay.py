import unittest

import numpy as np

from .module import create


class ChannelRMSTest(unittest.TestCase):
    def test_each_channel_has_its_own_output(self):
        result = create({}, None).predict(np.array([[0, -3, 1000], [0, 3, -1000]], dtype=np.int16))
        self.assertEqual(result.value, [0., 3., 1000.])
        self.assertEqual(result.value, result.decision)
