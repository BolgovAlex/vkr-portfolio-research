from collections import defaultdict
from fractions import Fraction
from itertools import combinations_with_replacement
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r201 import feed
from r201.results.sol_3.api import money


def fixture(side, width, cap, n, ticks, tail=False):
    mid2 = 200_001
    d, safe = feed.terms(side, mid2)
    p0 = safe - d * cap
    g0 = 2 * p0 - d * 5
    return {
        "side": side,
        "symbol": "AMZN",
        "mid2": mid2,
        "d": d,
        "p0": p0,
        "p10": p0 + d * width,
        "safe": safe,
        "width": width,
        "cap": cap,
        "signal_ns": 10,
        "arrival_ns": 10,
        "shares": 100,
        "delay_ms": 0,
        "g0": g0,
        "g10": g0 + n * p0 + d * ticks,
        "q0": 2,
        "q10": n + 2,
        "q_hi": 100 if tail else n + 2,
        "n": n,
        "ticks": ticks,
        "tail": tail,
    }


class MoneyTests(unittest.TestCase):
    def test_archive_buy_caps_visible_and_unknown_money_separately(self):
        c = next(c for c in feed.cases() if c["id"] == "AMZN-37800-BUY-10000-0")
        row = money(c)
        self.assertEqual((row["visible_lo"], row["visible_hi"], row["hi"]), (719, 1446, 10000))
        self.assertEqual((row["gross_lo"], row["gross_hi"]), (16_104_681, 32_396_032))
        self.assertEqual(row["full"], "UNKNOWN")
        self.assertEqual(Fraction(row["cash"]["reserve_usd"]), Fraction("2241472.24"))
        self.assertEqual(Fraction(row["fee_hi_usd"]), Fraction("97.188096"))
        self.assertEqual(Fraction(row["cash"]["debit_hi_usd"]), Fraction("324057.508096"))
        tail = row["tail"]
        self.assertEqual(tail["additional_hi"], 8_554)
        self.assertEqual(tail["gross_all_hi"], 224_074_064)
        self.assertEqual(Fraction(tail["cash_all"]["release_lo_usd"]), Fraction("59.377808"))

    def test_archive_sale_interior_quantity_exact_claim_and_no_cash(self):
        c = next(c for c in feed.cases() if c["id"] == "INTC-36000-SELL-10000-0")
        row = money(c)
        self.assertEqual((row["visible_lo"], row["visible_hi"]), (8_156, 8_156))
        self.assertEqual((row["gross_lo"], row["gross_hi"]), (22_293_685, 22_293_685))
        self.assertEqual(Fraction(row["fee_lo_usd"]), Fraction("66.881055"))
        self.assertEqual(Fraction(row["cash"]["receivable_lo_usd"]), Fraction("222869.968945"))
        self.assertEqual(row["cash"]["receivable_lo_usd"], row["cash"]["receivable_hi_usd"])
        self.assertEqual(row["cash"]["cash_increase_before_credit_usd"], "0")

    def test_fixed_quantity_can_have_multiple_sums_in_model(self):
        for side in ("BUY", "SELL"):
            c = fixture(side, width=5, cap=3, n=2, ticks=7)
            row = money(c)
            gross = sorted(c["g0"] + c["p0"] + c["d"] * t for t in (2, 3))
            self.assertEqual((row["visible_lo"], row["visible_hi"]), (3, 3))
            self.assertEqual((row["gross_lo"], row["gross_hi"]), tuple(gross))

    def test_small_aggregates_and_both_money_witnesses(self):
        for width in range(1, 6):
            for tail in (False, True):
                edge = width - int(tail)
                for n in range(5):
                    by_ticks = defaultdict(list)
                    for distances in combinations_with_replacement(range(1, edge + 1), n):
                        by_ticks[sum(distances)].append(distances)
                    for cap in range(width):
                        for ticks, paths in by_ticks.items():
                            for side in ("BUY", "SELL"):
                                self.check_domain(fixture(side, width, cap, n, ticks, tail), paths)

    def check_domain(self, c, paths):
        def replay(distances):
            accepted = [u for u in distances if u <= c["cap"]]
            total = c["g0"] + len(accepted) * c["p0"] + c["d"] * sum(accepted)
            return c["q0"] + len(accepted), total

        outcomes = sorted(replay(path) for path in paths)
        row = money(c)
        self.assertEqual((row["visible_lo"], row["gross_lo"]), outcomes[0])
        self.assertEqual((row["visible_hi"], row["gross_hi"]), outcomes[-1])
        for witness, expected in zip(
            (row["witnesses"][0], row["witnesses"][-1]),
            (outcomes[0], outcomes[-1]),
        ):
            distances = tuple(u for u, count in witness for _ in range(count))
            self.assertIn(distances, paths)
            self.assertEqual(replay(distances), expected)

    def test_missing_and_conflicting_aggregate(self):
        c = fixture("BUY", width=5, cap=3, n=2, ticks=7)
        self.assertEqual(money(dict(c, g0=None))["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            money(dict(c, ticks=100))


if __name__ == "__main__":
    unittest.main()
