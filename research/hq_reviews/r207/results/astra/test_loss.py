"""Проверка долей AMZN, денежных границ и роли неизвестного остатка"""

from collections import Counter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r207 import feed
from r207.results.astra.api import loss, study


def forced_fail(c, mark):
    """Независимая проверка в миллионных USD по наиболее выгодной сумме"""
    n, m, d = c["shares"], c["mid2"], c["d"]
    for row in c["arrivals"]:
        if row["hi"] >= n:
            continue
        for q in range(row["lo"], row["hi"] + 1):
            a, b = feed.sections(row, q)
            g = a if d == 1 else b
            micros = 5000 * d * (2 * g + (n - q) * mark - n * m) + 3 * g
            if micros <= 5 * n * m:
                break
        else:
            return True
    return False


class Archive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_denominators(self):
        cases = self.result["cases"]
        self.assertEqual(Counter(x["safe_status"] for x in cases.values()),
                         dict(PASS=302, FAIL=19, UNKNOWN=9, NO_NEXT=30))
        self.assertEqual(Counter(x["base_status"] for x in cases.values()),
                         dict(PASS=280, FAIL=50, NO_NEXT=30))
        plans = tuple(feed.cases())
        marks = feed.marks()
        for mode, count, share in (("Q2000", 8, "7/8"), ("USD100000", 3, "2/3")):
            failures = set()
            for c in plans:
                if c["mode"] == mode and (mark := marks[c["signal_id"]]) is not None:
                    if forced_fail(c, mark):
                        failures.add(c["id"])
            self.assertEqual(failures, {p["id"] for p in plans if p["mode"] == mode
                                        and cases[p["id"]]["safe_status"] == "FAIL"})
            stats = self.result["summary"][mode]["ALL"]["safe"]
            self.assertEqual((stats["marked"], len(failures), stats["amzn_fail_share"]),
                             (66, count, share))

    def test_sale_and_shared_prefix(self):
        key = "AMZN-48600-SELL/USD100000"
        x = self.result["cases"][key]["delays"][0]["safe"]["partial"]
        self.assertEqual(x["first_pass"]["q"], 387)
        self.assertEqual(x["first_pass"]["loss_micros"], 99_611_826)
        self.assertEqual(x["first_all_pass_q"], 389)
        c = next(p for p in feed.cases() if p["id"] == key)
        mark = feed.marks()[c["signal_id"]]
        costs = [10_000 * feed.cost(c, 387, g, mark)
                 for g in feed.sections(c["arrivals"][0], 387)]
        self.assertEqual(costs, [100_741_487, 99_611_826])
        self.assertLess(costs[1], 5 * c["nominal2"])
        self.assertGreater(costs[0], 5 * c["nominal2"])
        for group, value in (("one_delay", 1_636_051_756), ("all_delays", 1_564_118_131)):
            bound = self.result["improvement"][group]
            self.assertEqual((bound["lower_micros"], bound["upper_micros"]), (value, value))


def sample(hi) -> dict:
    plan = dict(signal_id="TEST", symbol="TEST", side="BUY", d=1, signal_ns=0,
                mid2=20_000, safe=10_006, p0=10_001, shares=2)
    rows = [
        dict(plan, delay_ms=ms, arrival_ns=ms * 1_000_000, shares=10_000,
             q0=0, g0=0, lo=0, visible_hi=0, hi=hi, q10=0, g10=0, blocks=[],
             edge=0, cap=5, tail_possible=bool(hi))
        for ms in feed.DELAYS
    ]
    return feed.combine(plan, rows)


class Edges(unittest.TestCase):
    def test_budget_equality_and_missing_mark(self):
        c = sample(0)
        self.assertEqual(loss(c, 20_020)["safe_status"], "PASS")
        self.assertEqual(loss(c, 20_021)["safe_status"], "FAIL")
        self.assertEqual(loss(c, None)["base_status"], "NO_NEXT")

    def test_only_full_can_pass(self):
        c = sample(10_000)
        result = loss(c, 20_100)
        self.assertEqual((result["safe_status"], result["base_status"]), ("UNKNOWN", "FAIL"))
        part = result["delays"][0]["safe"]["partial"]
        self.assertEqual((part["lo"], part["hi"], part["first_pass"]), (0, 1, None))
        self.assertEqual(part["first_fail"]["q"], 0)
        self.assertEqual(c["arrivals"][0]["hi"], 10_000)
        c["arrivals"][1]["hi"] = 1
        self.assertEqual(loss(c, 20_100)["safe_status"], "FAIL")

    def test_clock(self):
        c = sample(0)
        c["arrivals"][0]["arrival_ns"] += 1
        with self.assertRaises(ValueError):
            loss(c, 20_020)
