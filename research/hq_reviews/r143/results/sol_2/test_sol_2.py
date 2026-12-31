"""Учебные проверки вклада, фиксированного входа и раскрытия"""

import sys
import unittest
from math import fsum, log
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r143 import feed
from r143.results.sol_2 import report
from r143.results.sol_2.api import Invalid, attribution, monthly


def fixture(actual):
    equal = (12 / 256,) * 4
    hist = (13 / 256, 11 / 256, 11 / 256, 13 / 256)
    goals = dict(hist=hist, equal=equal, base=equal)
    return dict(goals=goals, r=actual,
                groups=dict(buy=dict(ids=(0, 1)), sell=dict(ids=(2, 3))),
                g={k: fsum((1.0, *(a * b for a, b in zip(v, actual, strict=True)))) for k, v in goals.items()})


class Sol2Tests(unittest.TestCase):
    def test_equal_factors_keep_nonzero_opposite_contributions(self):
        row = fixture((0.125, 0.0, 0.125, 0.0))
        value = attribution((row,), "equal")
        self.assertEqual(row["g"]["hist"], row["g"]["equal"])
        self.assertAlmostEqual(value["buys"], 0.125 / 256 / row["g"]["equal"])
        self.assertAlmostEqual(value["sells"], -value["buys"])
        self.assertEqual(value["total"], 0)
        self.assertEqual(value["shortfall"], 0)

    def test_negative_part_and_both_log_comparisons(self):
        row = fixture((-0.5, -0.1, -0.25, 0.0))
        for control in ("base", "equal"):
            result = monthly(row, control)
            gh, gc = row["g"]["hist"], row["g"][control]
            self.assertAlmostEqual(log(gh) - log(gc), result["total"])
            self.assertAlmostEqual(result["buys"] + result["sells"], result["total"])
            self.assertAlmostEqual(result["shortfall"], gc - gh)
        row["r"] = (None, -0.1, -0.25, 0.0)
        with self.assertRaisesRegex(Invalid, "^OUTCOME_UNKNOWN$"):
            monthly(row, "base")

    def test_changed_first_outcome_cannot_modify_the_next_B_input(self):
        dates = ("2000-01-31", "2000-02-29", "2000-03-31")
        c0, x0, h0 = (0.0, 0.0), (0.05, 0.03), (0.06, 0.02)
        c1, x1, h1 = (0.048, 0.031), (0.048, 0.031), (0.06, 0.02)

        def replay(first):
            def events(_root, *, with_close, through):
                self.assertTrue(with_close)
                self.assertEqual(through, dates[1])
                for i, (c, x, h, actual) in enumerate(((c0, x0, h0, first), (c1, x1, h1, (0.20, 0.0)))):
                    day, end = dates[i:i + 2]
                    fee = feed.FEE * fsum(feed.sides(c, 0.0, x))
                    yield "signal", dict(job=dict(day=day, end=end, ready=True),
                                         books=dict(B=dict(c=c, x=x, e=0.0, fee=fee), H=dict(x=h)))
                    baseline = fsum((1 - fee, *(a * r for a, r in zip(x, actual, strict=True))))
                    yield "close", dict(day=day, end=end, actual=actual, books=dict(B=dict(multiplier=baseline)))

            with (patch.object(feed, "N", 2), patch.object(feed, "DAYS", dates),
                  patch.object(feed.previous, "events", events)):
                return tuple(feed.walk(Path("unused")))

        first = replay((0.25, 0.0))
        alternative = replay((0.0, 0.25))
        self.assertEqual(first[0]["goals"], alternative[0]["goals"])
        self.assertNotEqual(first[0]["g"]["hist"], alternative[0]["g"]["hist"])
        self.assertEqual(first[1], alternative[1])
        self.assertEqual(first[1]["c"], c1)

    def test_sparse_side_cannot_be_recovered_from_the_known_total(self):
        buys = [(i + 1) / 1000 for i in range(20)]
        sells = [0.0] * 16 + [0.001, -0.002, 0.003, -0.003]
        total = [a + b for a, b in zip(buys, sells, strict=True)]
        release = report.Release(20, [total])
        self.assertTrue(release.allow(total))
        self.assertFalse(release.both(buys, sells))

    def test_known_constant_and_neighboring_totals_do_not_expose_a_single_month(self):
        release = report.Release(20, [])
        self.assertFalse(release.allow([0.1] * 19 + [0.2]))
        varied = [(i + 1) / 1000 for i in range(20)]
        self.assertTrue(release.allow(varied))
        self.assertFalse(release.allow([*varied[:-1], 0.10]))


if __name__ == "__main__":
    unittest.main()
