"""Авторские проверки на вымышленных состояниях"""

from math import expm1
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r158 import feed
from api import cash_upper, joint_possible, liquidity
from run import report


def made_up(exit_fraction=0.1, *, ready=True):
    # Номиналы в долях вымышленного счета 100 000 USD
    c = (0.229929,) + (0.09,) * 6 + (0.030071,) + (0.0,) * 4
    y = (0.099929,) + c[1:8] + (0.08, 0.0, 0.0, 0.0)
    z = (0.099929, 0.0, 0.0, 0.07, 0.09, 0.09, 0.09, 0.030071, 0.08, 0.08, 0.08, 0.04)
    ratios = {"H": (0.0,), "B": (expm1(-feed.DELTA) / 0.75,)}
    if not ready:
        c, y, z, exit_fraction = (), (), (), 1.0
        ratios = dict.fromkeys(feed.MODELS, (0.0,))
    spans = {name: feed.bracket(values) for name, values in ratios.items()}
    lambdas = dict(joint=max(v[1] for v in spans.values()),
                   robust=0.05, half=0.5, full=1.0, hist=spans["H"][1])
    weights = {name: tuple(a + lam * (b - a) for a, b in zip(y, z, strict=True))
               for name, lam in lambdas.items()}
    return dict(c=c, e=exit_fraction, t=0.001, y=y, ready=ready,
                ratios=ratios, spans=spans, weights=weights)


class LiquidityTests(unittest.TestCase):
    def test_artificial_cash_and_both_forecasts_do_not_overlap(self):
        row = made_up()
        row.update(net=object(), actual=object())
        result = liquidity((row,))
        self.assertEqual(result["floor_short"], 0)
        self.assertEqual(result["no_solution"], 1)
        self.assertEqual(result["before"], dict(joint=1, robust=0, half=1, full=1, hist=0))
        self.assertEqual(result["half_sales"], dict.fromkeys(feed.RULES, 0))
        floor_book = feed.funding(dict(row, weights={"y": row["y"]}), "y")
        full_book = feed.funding(row, "full")
        self.assertAlmostEqual(floor_book["cash_before"], 0.1)
        self.assertAlmostEqual(cash_upper(0.1, 1.001 * floor_book["buys"],
                                         1.001 * full_book["buys"]), 1992 / 20020, places=8)

    def test_empty_full_and_zero_cost_intervals(self):
        self.assertIsNone(cash_upper(0.1, 0.12, 0.12))
        self.assertEqual(cash_upper(0.1, 0.1, 0.1), 1)
        self.assertEqual(cash_upper(0, 0, 0), 1)
        self.assertEqual(cash_upper(0, feed.EPS, 1), 0)
        self.assertAlmostEqual(cash_upper(0, 0, 1), feed.EPS)
        row = made_up(exit_fraction=0.125)
        result = liquidity((row,))
        self.assertEqual(result["floor_short"], 1)
        self.assertEqual(result["no_solution"], 1)

    def test_half_access_counts_net_proceeds_rather_than_gross(self):
        row = made_up(exit_fraction=0.16944)
        book = feed.funding(row, "full")
        self.assertAlmostEqual(book["cash_before"] + book["sales"] / 2, 1.001 * book["buys"])
        self.assertEqual(liquidity((row,))["half_sales"]["full"], 1)

    def test_cash_boundary_inside_the_bracket(self):
        lo, width = 0.25, 2.0 ** (-feed.STEPS)
        target = lo + width / 4
        ratios = (expm1(-feed.DELTA) / (1 - target),)
        row = {"ratios": {"H": (0.0,), "B": ratios},
               "spans": {"H": (0.0, 0.0), "B": feed.bracket(ratios)}}
        self.assertEqual(row["spans"]["B"], (lo, lo + width))
        self.assertFalse(joint_possible(row, lo))
        self.assertTrue(joint_possible(row, lo + width / 2))
        self.assertTrue(joint_possible(row, lo + width))

    def test_compulsory_exit_only_needs_no_cash_for_buys(self):
        result = liquidity((made_up(ready=False),))
        self.assertEqual(result["floor_short"], 0)
        self.assertEqual(result["no_solution"], 0)
        for key in ("before", "half_sales"):
            self.assertEqual(result[key], dict.fromkeys(feed.RULES, 0))

    def test_calendar_keeps_all_probes(self):
        output = report((made_up(),) * 205 + (made_up(ready=False),) * 65)
        self.assertEqual(set(output), {"result"})
        self.assertEqual(output["result"]["before"]["joint"], 205)
        self.assertEqual(output["result"]["no_solution"], 205)
