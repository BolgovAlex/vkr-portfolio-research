"""Сверка разложения и порогов на закрытых TEST"""

from copy import deepcopy
from fractions import Fraction as Q
from math import gcd
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r198 import feed
from r198.results.astra import api


def capital(s, stage):
    credited = sum(v for k, v in s["claims"].items() if s["credits"][k])
    earned = sum(s["dividends"][k] * q for k, q in s["old"].items())
    cash = s["cash"] + credited
    claims = sum(s["claims"].values()) - credited + earned
    for t in feed.trades(s, stage).values():
        if t["qty"] < 0:
            claims += t["net"]
        else:
            cash += t["net"]
    return cash + claims + sum(
        q * s["next"]["marks"][k] * feed.CENT for k, q in feed.positions(s, stage).items()
    )


def tiny(price, buy, sell):
    """Другой нормализованный TEST, по одной акции на каждой включенной стороне"""
    marks = {"TEST_X": price, "TEST_Y": price}
    fee = 3 * price
    return {
        "step": 80, "active": list(marks), "marks": marks,
        "next": {"step": 81, "active": list(marks), "marks": marks.copy()},
        "cash": 10 * feed.USD, "nav": 10 * feed.USD + price * feed.CENT,
        "old": {"TEST_X": 1}, "dividends": {"TEST_X": 0}, "claims": {}, "credits": {},
        "sales": {"TEST_X": dict(qty=-1, price=price, fee=fee, net=price * feed.CENT - fee)}
        if sell else {},
        "buys": {"TEST_Y": dict(qty=1, price=price, fee=fee, net=-price * feed.CENT - fee)}
        if buy else {},
    }


class RotationTest(unittest.TestCase):
    def test_all_closures(self):
        rows = api.study()["cases"]
        self.assertEqual(len(rows), 9)
        for key, s in feed.cases():
            r = rows[key]
            self.assertEqual(r["status"], "PASS")
            self.assertEqual(Q(r["common"]) + Q(r["selection"]), r["gross"])
            self.assertEqual(r["net"], capital(s, "DONE") - capital(s, "HOLD"))
            if key.endswith("/none"):
                self.assertEqual((r["net"], r["move"], r["spread"]), (0, None, None))
            if key.endswith("/half"):
                self.assertEqual((r["net"], r["selection"], r["spread"]), (-112997, "0", None))
                self.assertEqual(r["move_limit"]["relation"], "LE")
                self.assertEqual(r["move_limit"]["ticks"], -12)
        self.assertEqual([rows[m + "/full"]["net"] for m in "BHM"],
                         [-1_281_456, -5_819_119, -4_559_162])

    def test_boosted_and_break_even(self):
        s = dict(feed.cases())["B/full"]
        original = deepcopy(s)
        r = api.rotation(s)
        self.assertEqual(s, original)
        self.assertEqual((r["bought"], r["sold"]), (651_250_000, 120_000_000))
        self.assertEqual((r["slippage"], r["fee"]), (510_000, 231_456))
        self.assertEqual(Q(r["selection"]), Q(66_320_000, 617))
        self.assertEqual(Q(r["spread_limit"]["threshold"]), Q(53561147, 7815000000))
        self.assertEqual(r["spread_limit"]["ticks"], 65)
        self.assertEqual(r["net"] + 64 * 2 * feed.CENT, -1456)
        self.assertEqual(r["net"] + 65 * 2 * feed.CENT, 18544)

    def test_full_thresholds_and_integer_sides(self):
        for key, s in feed.cases():
            if not key.endswith("/full"):
                continue
            r = api.rotation(s)
            b, p = r["bought"] // feed.CENT, r["sold"] // feed.CENT
            g = gcd(b, p)
            buy = sum(t["qty"] * s["next"]["marks"][i] for i, t in s["buys"].items())
            sold = sum(-t["qty"] * s["next"]["marks"][i] for i, t in s["sales"].items())
            for name, db, ds in (("move", b // g, p // g), ("spread", 1, -1)):
                limit = r[name + "_limit"]
                t = limit["ticks"]
                change = (db - ds) * feed.CENT
                coef = Q(change) / Q(limit["step"])
                self.assertEqual(coef * (Q(limit["threshold"]) - Q(r[name])), -r["net"])
                self.assertGreaterEqual(r["net"] + change * t, 0)
                self.assertLess(r["net"] + change * (t - 1), 0)
                # При цене от цента остаток суммы представим через 1 или через 2 и 3
                for side, amount in (("buys", buy + t * db), ("sales", sold + t * ds)):
                    counts = [abs(v["qty"]) for v in s[side].values()]
                    spare = amount - sum(counts)
                    self.assertGreaterEqual(spare, 0)
                    self.assertTrue(1 in counts or (2 in counts and 3 in counts and spare != 1))

    def test_equal_bases_and_floor(self):
        s = tiny(1, True, True)
        r = api.rotation(s)
        self.assertEqual((r["common"], r["net"]), ("0", -6))
        self.assertEqual(r["move_limit"]["relation"], "CONSTANT")
        self.assertIsNone(r["move_limit"]["threshold"])
        self.assertEqual(r["spread_limit"]["scope"], "NONE")
        s["next"]["marks"]["TEST_Y"] = 2
        self.assertEqual(api.rotation(s)["move_limit"]["scope"], "ALL")
        self.assertEqual(api.rotation(tiny(1, False, True))["move_limit"]["scope"], "NONE")

    def test_improved_buy_and_failure(self):
        s = tiny(100, True, False)
        s["buys"]["TEST_Y"].update(price=99, fee=297, net=-990297)
        r = api.rotation(s)
        self.assertEqual((r["cost"], r["net"], r["spread_limit"]), (-9703, 9703, None))
        self.assertEqual(r["move_limit"]["relation"], "GE")
        self.assertEqual(api.rotation(dict(s, dividends={}))["status"], "UNKNOWN")
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.rotation(dict(s, nav=1))


if __name__ == "__main__":
    unittest.main()
