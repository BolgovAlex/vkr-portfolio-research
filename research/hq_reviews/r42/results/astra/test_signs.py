"""Изолированные проверки двух независимых книг и целых границ"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from inputs import index
from run import one_group
from signs import UNIT, Product, compare, reversal, runs, units


def sample(g="1", nav=100, error=1):
    return Product((units(g),)*60, units(nav), error)


class Tests(unittest.TestCase):
    def test_equal_dollars_different_nav(self):
        a, b = sample(nav=200), sample(nav=100)
        self.assertEqual(compare(a.at(units(1)), b.at(units(1))), "POS")
        self.assertEqual(compare(a.at(units(3)), b.at(units(1))), "NEG")

    def test_no_order(self):
        books = {"H": sample("1.01"), "B": sample()}
        old, new = one_group([{"H": 0, "B": units(2)}, {"H": 0, "B": 0}], "H", "B", books)
        self.assertEqual(old, ["POS", "POS"])
        self.assertEqual(old, new)
        other = [{"H": units(2), "B": 0}, {"H": 0, "B": 0}]
        old, new = one_group(other, "H", "B", books)
        self.assertEqual(old, ["NEG", "POS"])
        self.assertEqual(old, new)

    def test_full_depth_and_disappearance(self):
        books = {"H": sample("1.01"), "B": sample()}
        points = [{"H": units(i), "B": units(i)} for i in (3, 2, 1, 0)]
        old, new = one_group(points, "H", "B", books)
        self.assertEqual(old[-1], "POS")
        self.assertEqual(new, ["POS"]*4)
        self.assertEqual(reversal(old, new), "UNKNOWN")
        self.assertEqual(reversal(["NEG", "POS"], ["POS", "POS"]), "DISAPPEARS")
        self.assertEqual(reversal(["NEG", "NEG", "POS"], ["POS", "NEG", "POS"]), "PERSISTS")

    def test_exact_touch_and_rounded_touch(self):
        for error, expected in ((0, "ZERO"), (1, "UNKNOWN")):
            left = sample("1.01", error=error)
            right = sample(error=error)
            self.assertEqual(compare(left.at(units(1)), right.at(0)), expected)
            self.assertEqual(compare(left.at(units("0.999999")), right.at(0)), "POS")
            self.assertEqual(compare(left.at(units("1.000001")), right.at(0)), "NEG")

    def test_nonpositive(self):
        a = sample()
        for x in (100, 101):
            self.assertEqual(compare(a.at(units(x)), a.at(0)), "UNKNOWN")
            self.assertEqual(compare(a.at(0), a.at(units(x))), "UNKNOWN")
        self.assertIsNone(sample("0").at(0))

    def test_mixed_scenarios(self):
        a = Product((units("1.5"), units("0.6")), units(100))
        b = Product((UNIT, UNIT), units(100))
        self.assertEqual(compare(a.at(0), b.at(0)), "NEG")
        self.assertEqual(compare(a.at(0), b.at(units(10))), "POS")

    def test_nonmonotone_runs(self):
        labels = ["POS", "NEG", "NEG", "ZERO", "UNKNOWN", "POS", "POS"]
        got = [(r["first_depth"], r["last_depth"], r["sign"]) for r in runs({}, labels)]
        self.assertEqual(got, [(0, 0, "POS"), (1, 2, "NEG"), (3, 3, "ZERO"),
                               (4, 4, "UNKNOWN"), (5, 6, "POS")])

    def test_decimal_and_keys(self):
        self.assertEqual(units("0.000001"), 10**30)
        with self.assertRaisesRegex(ValueError, "decimal"):
            units("1e-37")
        with self.assertRaisesRegex(ValueError, "key"):
            index([{"k": "a"}]*2, "k")


if __name__ == "__main__":
    unittest.main(verbosity=2)
