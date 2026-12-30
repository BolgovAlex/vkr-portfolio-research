import importlib.util
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "joint", Path(__file__).with_name("joint.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Joint(unittest.TestCase):
    def test_strict_cutoff(self):
        cutoff = datetime(2007, 5, 31, 22, tzinfo=UTC)
        flags = {s: {"A": {"rank": 0, "price7": 1}} for s in range(364, 426)}
        ready = {(s, "A"): cutoff - timedelta(seconds=1) for s in range(364, 424)}

        def current():
            return m.pick.choose(425, flags, ready, cutoff, "price7")

        self.assertEqual(current(), ["A"])
        ready[425, "A"] = cutoff + timedelta(days=12)
        del flags[424]
        self.assertEqual(current(), ["A"])
        ready[423, "A"] = cutoff
        self.assertEqual(current(), [])
        del flags[364]
        self.assertIsNone(current())

    def test_equal_edges(self):
        x = [[0.0, 1.0]] * 12
        for mode in m.MODES:
            trace, sq, dimension, tails = m.measures(x, mode)
            self.assertEqual((trace, sq, dimension), (0.0, 0.0, None))
            self.assertEqual(tails[6], 0.25)

    def test_shift(self):
        x = [[float(i)] * 2 for i in range(60)]
        y = m.scenario.scenario(x, "SHIFT")
        self.assertEqual(y[53], [53.0, 0.0])
        self.assertEqual(m.fractions(x, 6), 0.1)
        self.assertEqual(m.fractions(y, 6), 0.0)

    def test_unknown_and_zero(self):
        x = [[1.0, 2.0], [3.0, 4.0]]
        self.assertEqual(m.attrition.diagnose(x, [0, None]), (None, None))
        self.assertEqual(m.attrition.diagnose(x, [0, 0]), (0, [[], []]))
        self.assertEqual(m.holder.classify(None, []), "NO_LAYER")

    def test_first_matrix(self):
        x = m.matrices((425, "FIRST"))[425, "FIRST"]
        self.assertEqual(m.scenario.tail(x, 6), 198 / 7200)
        self.assertEqual(m.scenario.tail(m.scenario.scenario(x, "SHIFT"), 6), 66 / 7200)
        self.assertEqual(m.matrices((424, "LAST")), {})
