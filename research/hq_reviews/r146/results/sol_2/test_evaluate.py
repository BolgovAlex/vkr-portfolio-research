from fractions import Fraction as Q
from math import fsum, inf, log, nextafter
import unittest

from api import EPS, evaluate
from release import Release
from run import _compare, _scenario, measure


def plan(x, scale, cost=Q(0), fee_sale=Q(0)):
    stock = sum(x) * scale
    return dict(scale=scale, stock=stock, cash=1 - cost - stock, A=1 - cost,
                cost=cost, buys=Q(0), sells=fee_sale)


def fixture(x=(Q(1, 10),) * 4, rates=(-1.0, -1.0, 0.0, 0.0)):
    full = plan(x, Q(1))
    return dict(status="FULL", guard=full, cap=full, wipe=plan(x, Q(0)), x=x,
                r=rates, due=Q(4, 5), remaining=Q(4, 5), e=Q(0), c=x,
                day="2000-01-03", end="2000-02-01", ready=True)


def shared_growth(point, row):
    return fsum((float(point["A"]), *(float(point["scale"] * x) * r
                                     for x, r in zip(row["x"], row["r"], strict=True))))


class TestEvaluate(unittest.TestCase):
    def test_due_uses_mark_before_exit_fee(self):
        row = fixture()
        observed = evaluate(row)
        self.assertEqual(observed["factor"], 0.8)
        self.assertTrue(observed["outside"])
        self.assertEqual(observed["shortfall"], 0.0002)
        self.assertEqual(observed["log_cap"], 0.0)
        self.assertAlmostEqual(observed["log_wipe"], log(0.8))
        measured = measure(row, shared_growth)["flags"]
        self.assertFalse(measured["due"])
        self.assertTrue(measured["liquidation"])
        self.assertFalse(measured["both"])

    def test_inclusive_price_boundary_and_unheld_issues(self):
        x = (Q(1, 10), Q(1, 10), Q(0))
        row = fixture(x=x, rates=(-0.25, -0.5, -1.0))
        self.assertFalse(evaluate(row)["outside"])
        row["r"] = (nextafter(-0.25, -inf), -0.5, -1.0)
        self.assertTrue(evaluate(row)["outside"])
        row["guard"] = plan(x, Q(0))
        self.assertFalse(evaluate(row)["outside"])

    def test_shortfall_threshold_is_strict(self):
        row = fixture()
        row["remaining"] = Q("0.7998") + EPS
        self.assertEqual(evaluate(row)["shortfall"], float(EPS))
        self.assertFalse(measure(row, shared_growth)["flags"]["liquidation"])
        row["remaining"] += Q("0.000000000001")
        self.assertTrue(measure(row, shared_growth)["flags"]["liquidation"])

    def test_stop_and_missing_wipe(self):
        stopped = evaluate(dict(status="STOP"))
        self.assertEqual(stopped["status"], "STOP")
        self.assertTrue(all(value is None for key, value in stopped.items() if key != "status"))
        row = fixture()
        row["wipe"] = None
        observed = evaluate(row)
        self.assertIsNone(observed["log_wipe"])
        self.assertEqual(observed["factor"], 0.8)
        self.assertTrue(observed["outside"])
        row["r"] = (None, -1.0, 0.0, 0.0)
        self.assertEqual(evaluate(row)["status"], "UNKNOWN")

    def test_simple_change_and_pair_specific_coverage(self):
        row = fixture(x=(Q(1, 5),), rates=(0.2,))
        row.update(status="CUT", guard=plan(row["x"], Q(1, 2), Q("0.0001")),
                   cap=plan(row["x"], Q(1), Q("0.0002")), wipe=None,
                   due=Q(3, 4), remaining=Q(3, 4))
        available = measure(row, shared_growth)
        pair = available["pairs"]["cap"]
        self.assertAlmostEqual(float(pair["equity_pnl_bp"]), -0.02)
        self.assertEqual(pair["cost_pnl_bp"], Q("0.0001"))
        self.assertEqual(pair["simple_change_bp"], pair["equity_pnl_bp"] + pair["cost_pnl_bp"])
        stop = measure(dict(fixture(), status="STOP", guard=None, wipe=None), shared_growth)
        counts, _ = _compare([available, stop], [True, True], "cap")
        self.assertEqual((counts["months"], counts["paired"], counts["refused"]), (2, 1, 1))
        counts, _ = _compare([available, stop], [True, True], "wipe")
        self.assertEqual((counts["paired"], counts["refused"]), (0, 2))
        self.assertEqual(_scenario([available, stop], [True, True])["evaluated"], 1)


class TestRelease(unittest.TestCase):
    def test_prior_and_nested_release_cannot_reveal_small_difference(self):
        baseline = [0.002 + i / 10_000 for i in range(60)]
        sparse = [b + (0.001 if i in (0, 6, 11, 16) else 0) for i, b in enumerate(baseline)]
        gate = Release(60, [baseline], range(10, 60))
        self.assertIsNone(gate.mean(sparse, 60, 100))

        effects = [(i / 100) ** 2 if i >= 10 else 0 for i in range(60)]
        self.assertIsNotNone(gate.mean(effects, 60, 100))
        nested = [0 if i in (12, 14, 17) else x for i, x in enumerate(effects)]
        self.assertIsNone(gate.mean(nested, 57, 100))
        self.assertIsNotNone(gate.mean(effects, 50, 100))

    def test_support_need_not_reach_every_part_of_the_calendar(self):
        gate = Release(80, [], range(80))
        vector = [0.002 if i in (5, 15, 25, 35, 45) else 0.0 for i in range(80)]
        self.assertAlmostEqual(gate.mean(vector, 80, 100), 0.0125)
