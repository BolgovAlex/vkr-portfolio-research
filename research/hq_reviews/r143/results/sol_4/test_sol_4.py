import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r143 import feed
from r143.results.sol_4.analysis import MAX_SLIP, Probe, break_even, gains
from r143.results.sol_4.api import stress
from r143.results.sol_4.publication import root_publication, shown


def make_probe(hist, reference=1.0):
    return Probe(buy=0.2, sell=0, hist=hist, reference=reference, capital=0.9997, stock=0.5, largest=0.08)


class StressTest(unittest.TestCase):
    def test_equal_side_totals_still_reroute_notional(self):
        row = {
            "c": (0, 0, 0.09, 0.09), "e": 0.12,
            "goals": {"hist": (0.06, 0.02, 0.03, 0.07), "equal": (0.04, 0.04, 0.05, 0.05)},
            "g": {"hist": 1.03, "equal": 1.02},
        }
        h = feed.sides(row["c"], row["e"], row["goals"]["hist"])
        c = feed.sides(row["c"], row["e"], row["goals"]["equal"])
        for x, y in zip(h, c, strict=True):
            self.assertAlmostEqual(x, y)
        t = stress(row, "equal", 0.001)
        self.assertAlmostEqual(t["extra_buy"], 0.02)
        self.assertAlmostEqual(t["extra_sell"], 0.02)
        self.assertAlmostEqual(t["debit"], 0.00004)
        self.assertAlmostEqual(t["factor"], 1.02996)

    def test_fee_adjusted_extra_on_each_side(self):
        row = {
            "c": (0, 0.09),
            "goals": {"hist": (0.06, 0.07), "base": (0.01, 0.07)},
            "g": {"hist": 1.03, "base": 1.02},
        }
        at_buy = stress(row, "base", 0.001)
        self.assertAlmostEqual(at_buy["debit"], 0.001 * (1 + feed.FEE) * 0.05)
        row["goals"]["base"] = (0.06, 0.08)
        at_sell = stress(row, "base", 0.001)
        self.assertAlmostEqual(at_sell["debit"], 0.001 * (1 - feed.FEE) * 0.01)

    def test_cap_uses_capital_before_price_move(self):
        p = Probe(buy=0.04, sell=0.02, hist=1.2, reference=1.0,
                  capital=0.9997, stock=0.8 * 0.9997, largest=0.1 * 0.9997)
        self.assertEqual(p.limits(0), (False, False))
        self.assertEqual(p.limits(0.0001), (True, True))
        at = p.capital - p.cost(0.0001)
        contact = Probe(p.buy, p.sell, p.hist, p.reference, p.capital, 0.8 * at, 0.1 * at)
        self.assertEqual(contact.limits(0.0001), (False, False))

    def test_break_even_and_signs(self):
        p = make_probe(1.0002)
        probes = (p,)
        status, root = break_even(probes, gains(probes, 0), gains(probes, MAX_SLIP))
        self.assertEqual(status, "FOUND")
        self.assertAlmostEqual(root, (p.hist - p.reference) / p.cost(1), places=14)
        self.assertGreater(p.gain(root / 2), 0)
        self.assertLess(p.gain(root * 2), 0)
        self.assertAlmostEqual(p.gain(root), 0, places=14)

    def test_no_advantage_and_threshold_above_range(self):
        for hist, status in ((1.0, "NO_INITIAL_ADVANTAGE"), (0.99, "NO_INITIAL_ADVANTAGE"),
                             (1.01, "ABOVE_100_BPS")):
            probes = (make_probe(hist),)
            self.assertEqual(break_even(probes, gains(probes, 0), gains(probes, MAX_SLIP)), (status, None))

    def test_numeric_publication_blocks_one_month_difference(self):
        known = (0.0004,) * 6
        rare = (*known[:-1], 0.0005)
        self.assertEqual(shown(rare, [known]), (None, 6, "DIFFERENCE_WITHHELD"))
        self.assertEqual(shown((feed.EPS,) * 6, []), (None, 0, "LOW_SUPPORT"))
        self.assertEqual(shown(known, []), (4.0, 6, "OK"))

    def test_root_cannot_encode_a_single_initial_win(self):
        probes = (make_probe(1.0002),) + (make_probe(1.0),) * 5
        curves = {r: gains(probes, r / 10_000) for r in (0, 1, 10, 100)}
        status, root = break_even(probes, curves[0], curves[100])
        shown_root = root_publication("equal", status, root, probes, curves, probes)
        self.assertEqual(shown_root["status"], "LOW_SUPPORT")
        self.assertIsNone(shown_root["price_bps"])


if __name__ == "__main__":
    unittest.main()
