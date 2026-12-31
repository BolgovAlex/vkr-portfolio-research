from fractions import Fraction as Q
from math import log
import unittest

from api import evaluate
from release import Release
from run import measure, partition


def plan(scale, sells, cost):
    stock = scale * Q(2, 5)
    return dict(scale=scale, A=1 - cost, cost=cost, stock=stock,
                cash=1 - cost - stock, buys=Q(0), sells=sells)


def fixture(rate, status="CUT", ready=True):
    full = plan(Q(1), Q(0), Q(0))
    cut = plan(Q(1, 2), Q(1, 5), Q(3, 50_000))
    chosen = {"CUT": cut, "FULL": full, "STOP": None}[status]
    return dict(guard=dict(status=status, plan=chosen), raw=full,
                flat=dict(plan=chosen), x=(Q(2, 5),), r=(rate,),
                g=float(1 + Q(2, 5) * Q(str(rate))),
                D=chosen["cash"] if chosen else Q(6, 5), end="2000-01-01", ready=ready)


def shared_growth(point, row):
    return float(point["A"]) + float(point["stock"]) * row["r"][0]


class TestEvaluate(unittest.TestCase):
    def test_equal_factors_keep_offsetting_terms(self):
        result = evaluate(fixture(-0.0003))
        self.assertEqual(result["factor"], Q("0.99988"))
        self.assertEqual(result["log_change"], 0.0)
        expected = 0.00006 / 0.99988
        self.assertAlmostEqual(result["equity_term"], expected)
        self.assertAlmostEqual(result["cost_term"], -expected)

    def test_rising_market_has_price_of_protection(self):
        row = fixture(0.20)
        result = evaluate(row)
        self.assertEqual(result["factor"], Q("1.03994"))
        self.assertAlmostEqual(result["log_change"], log(1.03994 / 1.08))
        self.assertAlmostEqual(result["equity_term"] + result["cost_term"], result["log_change"])
        self.assertLess(result["equity_term"], 0)
        self.assertLess(result["cost_term"], 0)

    def test_stop_needs_no_outcome_and_unknown_is_not_zero(self):
        blocked = evaluate({"guard": {"status": "STOP", "plan": None}})
        self.assertEqual(blocked["status"], "STOP")
        for key in ("factor", "log_change", "equity_term", "cost_term"):
            self.assertIsNone(blocked[key])
        row = fixture(0.20)
        row["r"] = (None,)
        self.assertEqual(evaluate(row)["status"], "UNKNOWN")
        self.assertIsNone(evaluate(row)["log_change"])

    def test_refusal_excluded_from_both_denominators(self):
        rows = [measure(fixture(0.20), shared_growth),
                measure(fixture(0.0, status="STOP"), shared_growth),
                measure(fixture(0.02, status="FULL", ready=False), shared_growth)]
        all_rows, vectors = partition(rows, "ALL")
        ready, _ = partition(rows, "READY")
        self.assertEqual((all_rows["months"], all_rows["stop"], all_rows["measured"]), (3, 1, 2))
        self.assertEqual((ready["months"], ready["stop"], ready["measured"]), (2, 1, 1))
        self.assertEqual(ready["cut_cost_up_and_sales_up"], 1)
        self.assertAlmostEqual(sum(vectors["log_change_bp"]) / all_rows["measured"], log(1.03994 / 1.08) / 2)


class TestRelease(unittest.TestCase):
    def test_baseline_and_nested_release_cannot_reveal_four_months(self):
        old = [0.002 + i / 10_000 for i in range(40)]
        altered = [value + (0.001 if i in (0, 6, 11, 16) else 0) for i, value in enumerate(old)]
        guard = Release(len(old), [old])
        self.assertIsNone(guard.mean(altered, 40, 100))

        value = [(i / 100) ** 2 for i in range(40)]
        self.assertIsNotNone(guard.mean(value, 40, 100))
        self.assertIsNone(guard.mean([0 if i in (1, 2, 3, 4) else x for i, x in enumerate(value)], 36, 100))
        self.assertIsNotNone(guard.mean([3 * x for x in value], 40, 100))

    def test_calendar_groups_can_certify_a_widely_supported_novel_effect(self):
        prior = [[float(i == j) for i in range(50)] for j in range(50) if j % 10 < 6]
        vector = [0.002 if i % 10 == 7 else 0.0 for i in range(50)]
        guard = Release(len(vector), prior)
        self.assertAlmostEqual(guard.mean(vector, 50, 100), 0.02)

        shifted_prior = [[0.0] * 30 + row for row in prior]
        shifted = Release(80, shifted_prior, eligible_indices=range(30, 80))
        self.assertAlmostEqual(shifted.mean([0.0] * 30 + vector, 80, 100), 0.0125)
