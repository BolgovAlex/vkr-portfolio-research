"""Синтетическая проверка двух границ и неизменяемого пакета"""

import sys
import unittest
from math import log
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r161 import feed


def fixture(cap=0.05, budget=0.05, shift=0.4):
    a = np.array([[shift, 0.0], [shift, 0.0]])
    env = dict(
        A=1.0,
        caps=(cap, cap),
        hold=(0.0, 0.0),
        budget=budget,
        total=2 * cap,
        ready=True,
    )
    return feed.old.decide(env, dict(H=a, B=a[:, ::-1]))


class Checks(unittest.TestCase):
    def test_conflict(self):
        r = feed.decide(fixture())
        exact = log(1.02 / 1.01)
        self.assertTrue(r["bound"][0] <= exact <= r["bound"][1])
        self.assertTrue(
            np.allclose(r["p"]["C"], (0.025, 0.025), atol=1.0e-10, rtol=0.0)
        )
        self.assertEqual(r["status"], "NO")
        self.assertTrue(r["choice"])

    def test_singleton(self):
        r = feed.decide(fixture(budget=0.10))
        self.assertFalse(r["choice"])
        self.assertEqual(r["status"], "YES")
        self.assertEqual(set(r["p"].values()), {(0.05, 0.05)})

    def test_equal_and_ambiguous(self):
        self.assertEqual(feed.classify((0, feed.DELTA)), "YES")
        self.assertEqual(feed.classify((feed.DELTA, feed.DELTA + feed.PAD)), "UNKNOWN")
        self.assertEqual(feed.decide(fixture(shift=0.001))["status"], "YES")


if __name__ == "__main__":
    unittest.main()
