import sys
import unittest
from fractions import Fraction
from math import fsum
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r142.results.sol_4.api import _series, _signed, selection
from r142.results.sol_4.publication import _cross_pair_safe, release_totals, supported_span
from r142.results.sol_4.run import verify


def example(*, tiny=0.0):
    return {
        "months": ({
            "a": (0.20, 0.0, 0.10, 0.20), "b": (tiny, 0.25, 0.20, 0.10),
            "r": (0.08, -0.08, 0.12, -0.12), "m": 0.0,
        },),
        "k": (0.5,),
    }


class SelectionTest(unittest.TestCase):
    def test_signed_and_gross_partitions(self):
        case = example()
        out = selection(case)
        expected = dict(only_x=-0.008, only_y=-0.010, common=0.012, more_x=-0.002, more_y=-0.004)
        self.assertEqual(set(out), set(expected))
        for key, value in expected.items():
            self.assertAlmostEqual(out[key], value, places=14)
        series = _series(case)
        self.assertAlmostEqual(fsum(series["total"]), -0.006, places=14)
        self.assertAlmostEqual(fsum(series["common_abs"]), 0.012, places=14)

    def test_tiny_position_moves_presence_but_preserves_direction(self):
        before, after = selection(example()), selection(example(tiny=0.00001))
        self.assertEqual(after["only_x"], 0)
        self.assertAlmostEqual(after["common"] - before["common"], -0.0079996, places=14)
        self.assertAlmostEqual(after["more_x"] - before["more_x"], 0.0000004, places=14)
        self.assertEqual(after["more_y"], before["more_y"])

    def test_cash_month_and_equal_positions(self):
        case = {
            "months": (
                {"a": (), "b": (), "r": (), "m": 0.0},
                {"a": (0.25,), "b": (0.25,), "r": (0.10,), "m": 0.05},
            ),
            "k": (10.0, 0.1),
        }
        self.assertTrue(all(x == 0 for x in selection(case).values()))

    def test_full_reconciliation_and_wrong_sign(self):
        month = dict(example()["months"][0], fx=0.001, fy=0.002)
        gx = 1 + fsum(a*r for a, r in zip(month["a"], month["r"], strict=True)) - month["fx"]
        gy = 1 + fsum(b*r for b, r in zip(month["b"], month["r"], strict=True)) - month["fy"]
        case = {"months": (month,), "k": (1.0,), "x": (1-gx,), "y": (1-gy,), "wx": (1.0,), "wy": (1.0,)}
        series = _series(case)
        signed = _signed(series)
        verify(case, series, signed)
        with self.assertRaisesRegex(ValueError, "SELECTION_BRIDGE"):
            verify(case, series, signed | {"only_x": -signed["only_x"]})

    def test_algebraic_difference_can_expose_one_month(self):
        shared = tuple(Fraction(1) for _ in range(10))
        one_change = (*shared[:-1], Fraction(2))
        disjoint = (Fraction(0),) * 5 + (Fraction(1),) * 5
        self.assertTrue(supported_span([shared, disjoint]))
        self.assertFalse(supported_span([shared, one_change]))

    def test_safe_support_with_overlapping_bases(self):
        dates = tuple(Fraction(i) for i in range(1, 8))
        # Ненулевая квадратичная комбинация имеет максимум два нулевых месяца
        self.assertTrue(supported_span([(Fraction(1),) * 7, dates, tuple(t*t for t in dates)]))

    def test_cross_pair_triangle_can_expose_one_month(self):
        a = (Fraction(1),) * 10
        b = tuple(Fraction(i) for i in range(1, 11))
        both = tuple(x + y for x, y in zip(a, b, strict=True))
        one_change = (*both[:-1], both[-1] + 1)
        visible = {("B-H", "common"): a, ("H-M", "common"): b}
        self.assertTrue(_cross_pair_safe("B-M", "common", both, visible))
        self.assertFalse(_cross_pair_safe("B-M", "common", one_change, visible))

    def test_publication_hides_rare_side_of_signed_gross_pair(self):
        month = {"a": (0.2, 0.0), "b": (0.0, 0.0), "r": (-0.1, 0.1), "m": 0.0}
        other = dict(month, r=(0.1, -0.1))
        case = {"months": (month,) * 5 + (other,), "k": (1.0,) * 6}
        rows = {r["metric"]: r for r in release_totals({"B-H": _series(case)})}
        self.assertEqual(rows["only_x"]["status"], "OK")
        self.assertIsNotNone(rows["only_x"]["pp"])
        self.assertEqual(rows["only_x_abs"]["support_months"], 6)
        self.assertEqual(rows["only_x_abs"]["status"], "DIFFERENCE_WITHHELD")
        self.assertIsNone(rows["only_x_abs"]["pp"])
        self.assertEqual(rows["only_y"]["status"], "LOW_SUPPORT")


if __name__ == "__main__":
    unittest.main()
