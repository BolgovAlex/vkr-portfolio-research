from fractions import Fraction as Q
from math import fsum, log
import unittest

from api import evaluate
from release import Release, supported
from run import example, measure, partition


def plan(q, cost):
    return dict(q=q, stock=sum(q), cost=cost, cash=1 - cost - sum(q))


def fixture(rates=(0.2, -0.5)):
    ray = plan((Q("0.06"), Q("0.03")), Q("0.00009"))
    clip = plan((Q("0.07"), Q("0.05")), Q("0.00012"))
    targets = (Q("0.09"), Q("0.05"))
    return dict(status="CUT", ray=ray, clip=clip, r=rates, a=targets, x=targets,
                c=(Q(0), Q(0)), e=Q(0), ready=True, day="2000-01-03", end="2000-02-01")


def growth(point, row):
    return fsum((float(1 - point["cost"]), *(float(q) * r for q, r in zip(point["q"], row["r"], strict=True))))


class TestEvaluate(unittest.TestCase):
    def test_quantity_composition_and_costs_telescope(self):
        value = evaluate(fixture())
        self.assertAlmostEqual(value["exposure"], -0.001)
        self.assertAlmostEqual(value["composition"], -0.007)
        self.assertAlmostEqual(value["costs"], -0.00003)
        self.assertAlmostEqual(value["log_gap"], log(0.98888 / 0.99691))
        self.assertAlmostEqual(sum(value[key] for key in ("exposure", "composition", "costs")), -0.00803)

    def test_zero_ray_uses_zero_reference(self):
        row = fixture((0.2, 0.0))
        row["ray"] = plan((Q(0), Q(0)), Q(0))
        value = evaluate(row)
        self.assertEqual(value["exposure"], 0.0)
        self.assertAlmostEqual(value["composition"], 0.014)
        self.assertAlmostEqual(value["costs"], -0.00012)

    def test_stop_does_not_read_closing_prices(self):
        value = evaluate(dict(status="STOP"))
        self.assertEqual(value["status"], "STOP")
        self.assertTrue(all(v is None for key, v in value.items() if key != "status"))
        row = fixture((None, -0.5))
        self.assertEqual(evaluate(row)["status"], "UNKNOWN")
        self.assertIsNone(evaluate(row)["log_gap"])

    def test_unheld_missing_price_is_irrelevant(self):
        row = fixture()
        row["ray"] = plan((Q("0.06"), Q(0)), Q(0))
        row["clip"] = plan((Q("0.07"), Q(0)), Q(0))
        row["r"] = (0.25, None)
        value = evaluate(row)
        self.assertEqual(value["status"], "CUT")
        self.assertAlmostEqual(value["exposure"], 0.0025)

    def test_volume_events_have_separate_denominator(self):
        loss = measure(fixture(), growth)
        win = measure(fixture((0.2, 0.3)), growth)
        tied_plan = fixture()
        tied_plan["ray"] = tied_plan["clip"]
        cash = measure(tied_plan, growth)
        stop = measure(dict(fixture(), status="STOP", clip=None, ray=None), growth)
        counts, pnl = partition([loss, win, cash, stop], "ALL")
        self.assertEqual((counts["months"], counts["paired"], counts["stop"]), (4, 3, 1))
        self.assertEqual((counts["positive"], counts["negative"], counts["zero"]), (1, 1, 1))
        self.assertEqual((counts["volume_gains"], counts["volume_growth_win"]), (2, 1))
        self.assertEqual(sum(pnl["volume_with_growth"]), Q("0.03"))
        self.assertEqual(sum(pnl["volume_without_growth"]), Q("0.03"))

    def test_maximum_nominal_can_lose_in_growth(self):
        clip, ray = example()
        self.assertEqual(clip[0], Q("0.12"))
        self.assertGreater(clip[0], ray[0])
        self.assertLess(clip[1], ray[1])
        self.assertEqual(1 - Q("1.001") * clip[0] + Q("0.74925") * Q("0.05"), Q("0.9173425"))


class TestRelease(unittest.TestCase):
    def test_prior_and_small_volume_complement(self):
        whole = [0.002 + i / 10_000 for i in range(80)]
        tiny = [0.001 if i in (0, 6, 11, 16) else 0 for i in range(80)]
        mostly_wins = [b - v for b, v in zip(whole, tiny, strict=True)]
        gate = Release(80, [whole], range(80))
        self.assertFalse(supported(tiny))
        self.assertFalse(gate.allow(mostly_wins))
        wide = [0.002 if i in (5, 15, 25, 35, 45) else 0 for i in range(80)]
        self.assertIsNotNone(gate.mean(wide, 80, 100))
