from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r159 import feed
from r159.results.sol_4.api import _violates, slippage
from r159.results.sol_4.run import _public_result, section


def example(current, exit_sale, joint, fixed, past):
    return dict(c=current, e=exit_sale, t=feed.RATE,
                weights=dict(joint=joint, fixed=fixed, past=past))


def calendar(first, second, repeats):
    flat = example((), 0, (), (), ())
    return (first,) * repeats + (second,) * repeats + (flat,) * (270 - 2 * repeats)


class SlippageTests(unittest.TestCase):
    def setUp(self):
        smaller = (0.099985, 0.050015)
        larger = (0.075, 0.075)
        self.first = example((0.10, 0.05), 0.10, smaller, larger, larger)
        self.second = example((0.10, 0.05), 0.10, larger, smaller, larger)

    def test_equal_budget_and_common_calendar_extrema(self):
        result = slippage(calendar(self.first, self.second, 30))
        self.assertEqual(result["1"], dict(joint=0, fixed=0, past=0))
        self.assertEqual(result["10"], dict(joint=30, fixed=30, past=0))
        self.assertAlmostEqual(result["loss_min"], -0.0000044973, places=14)
        self.assertAlmostEqual(result["loss_max"], 0.0000044973, places=14)
        self.assertEqual((result["count_min"], result["count_max"]), (-27, 27))

    def test_recoverable_remainder_suppresses_both_loss_limits(self):
        # У обоих экстремумов по 27 вкладов, у остатка после их вычитания только два
        rows = calendar(self.first, self.second, 28)
        result = _public_result(rows)
        self.assertIsNone(result["loss_min"])
        self.assertIsNone(result["loss_max"])
        self.assertIn("UNKNOWN при недостаточной опоре", section(dict(status="OK", result=result)))
        self.assertEqual((result["count_min"], result["count_max"]), (-27, 27))

    def test_equal_sensitivity_can_have_different_limit_violations(self):
        row = example((0.10, 0, 0), 0, (0.05, 0.09998, 0.00002),
                      (0.05, 0.05, 0.05), (0.05, 0.05, 0.05))
        flat = example((), 0, (), (), ())
        result = slippage((row,) + (flat,) * 269)
        self.assertAlmostEqual(result["loss_min"], 0.0, places=14)
        self.assertAlmostEqual(result["loss_max"], 0.0, places=14)
        self.assertEqual((result["count_min"], result["count_max"]), (0, 1))

    def test_fee_adjusted_sale_and_equality_on_price_boundary(self):
        stock = 0.099978002
        for extra, failed in ((0, False), (feed.EPS / 2, False), (2 * feed.EPS, True)):
            with self.subTest(extra=extra):
                weight = stock + extra
                row = example((weight,), 0.20, (weight,), (weight,), (weight,))
                self.assertEqual(_violates(feed.execution(row, "joint"), 0.0001), failed)


if __name__ == "__main__":
    unittest.main()
