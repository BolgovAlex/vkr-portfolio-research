"""Условный пример, где постоянный денежный порог пропускает дефицит"""

from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import joint


def sample(peak, old):
    h = (Q(peak), Q(100))
    s = dict(
        history=h, c=(Q(old),) * 4, e=Q(0), x=(Q(1, 10),) * 4, D=joint.feed.floor(h)
    )
    s.update(
        raw=joint.feed.point(s, Q(1)),
        flat=joint.feed.protect(s, Q(3, 4)),
        guard=joint.feed.protect(s, s["D"]),
    )
    return s


class JointTests(unittest.TestCase):
    def test_past_peak(self):
        s = sample(120, 0)
        self.assertTrue(joint.compare(s)["unsafe"])
        self.assertEqual(joint.certificate(s)["status"], "CUT")
        self.assertEqual(s["guard"]["plan"]["cash"], Q(9, 10))
        self.assertNotIn("g", joint.signal(dict(s, g=None, r=None)))

    def test_exit_cost(self):
        s = sample(Q(400, 3), Q(1, 10))
        self.assertEqual(joint.certificate(s)["reason"], "EXIT_COST")
        self.assertIsNone(s["guard"]["plan"])

    def test_no_proceeds(self):
        s = sample(100, 0)
        s["e"] = Q(9, 10)
        s.update(raw=joint.feed.point(s, Q(1)), guard=joint.feed.protect(s, s["D"]))
        self.assertEqual(
            joint.check_funding(s, s["guard"]["plan"]), (True, True, False)
        )


if __name__ == "__main__":
    unittest.main()
