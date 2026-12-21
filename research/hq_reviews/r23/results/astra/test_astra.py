"""Искусственные проверки, без загрузки рыночного дня"""
import sys
import unittest
from fractions import Fraction as F
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import SIDES, limit, simulate, snapshot
from report import by_order, pair_stats, quantiles, summary, threshold

S = dict(symbol="T", status="OK", reason="", asks=[[1000100, 100], [1000300, 150]],
         bids=[[999900, 100], [999700, 150]], row=1, bound_ns=60*10**9, time_ps=0, age_ps=60*10**12)
NA = dict(S, status="UNKNOWN", reason="HALTED", asks=[], bids=[])


def trade(size=200, ticks=3, side="BUY", signal=S, arrival=S, ms=0):
    order = dict(order_id="T", case_id=f"T-{ms}", side=side, shares=size, offset_bp=0, symbol="T",
                 delay_ms=ms, signal_ns=S["bound_ns"], limit_1e4=1000000+100*ticks*SIDES[side])
    return simulate(order, signal, arrival)


class TestAstra(unittest.TestCase):
    def test_control(self):
        for side, d in SIDES.items():
            r = trade(side=side)
            self.assertEqual((r["status"], r["visible_shares"], r["vwap_usd"]),
                             ("FULL", 200, 100+d*F(2, 100)))
            self.assertEqual(r["fee_usd"], 6+d*F(12, 10000))
            self.assertEqual((r["usd"], r["bp"], r["best_bp"], r["extra_bp"]), (4, 2, 1, 1))
            self.assertEqual((r["l1_lo"], r["best_usd"], r["ten_usd"]), (100, 2, 20))

    def test_edges(self):
        for side in SIDES:
            for size, limit_ticks, status, q in ((100, 1, "FULL", 100), (250, 3, "FULL", 250),
                                                (300, 3, "PARTIAL", 250), (300, 4, "UNKNOWN", 250),
                                                (300, 0, "REJECT", 0), (200, 2, "PARTIAL", 100)):
                r = trade(size, limit_ticks, side)
                self.assertEqual((r["status"], r["visible_shares"], r["unfilled_visible"]),
                                 (status, q, size-q))
                self.assertEqual(r["reason"], "DEPTH" if status == "UNKNOWN" else "")
                self.assertEqual(r["vwap_usd"] is None, q == 0)
                if not q:
                    self.assertEqual((r["gross_usd"], r["fee_usd"], r["bp"]), (0, 0, None))

    def test_delay(self):
        for side in SIDES:
            moved = dict(S, asks=[[1000200, 1000]], bids=[[999800, 1000]])
            self.assertEqual(trade(100, 1, side, arrival=moved, ms=100)["status"], "REJECT")
            self.assertEqual(trade(100, 1, side, ms=0)["status"], "FULL")
        self.assertEqual(limit(S, "BUY", 10), 1001100)
        self.assertEqual(limit(S, "SELL", 10), 999000)
        self.assertIsNone(limit(NA, "BUY", 10))

    def test_boundaries(self):
        snapshot(S, "T", 1)
        for bad in (dict(S, age_ps=0), dict(S, asks=S["asks"][::-1]),
                    dict(S, bids=S["asks"]), dict(S, asks=[[1000100, 0]])):
            with self.assertRaises(ValueError):
                snapshot(bad, "T", 1)

    def test_unknown(self):
        dep, miss = trade(300, 4), trade(300, signal=NA)
        self.assertEqual(miss["reason"], "SIGNAL")
        self.assertEqual(trade(arrival=NA)["reason"], "ARRIVAL")
        for field in ("visible_shares", "unfilled_visible", "gross_usd", "fee_usd", "vwap_usd"):
            self.assertIsNone(miss[field])
        s = summary([dep, miss, trade(300, 0)])
        self.assertEqual((s["fill_lo"], s["fill_hi"]), (F(250, 900), F(600, 900)))
        self.assertEqual((s["reject_lo"], s["reject_hi"]), (F(1, 3), F(2, 3)))
        self.assertEqual((s["bp_p50"], s["n_exact_positive"]), (None, 0))

    def test_percentiles(self):
        self.assertEqual(quantiles(range(1, 21), "a"), {"a_p50": 10, "a_p95": 19})
        self.assertEqual(quantiles([2, 1, 9], "a"), {"a_p50": 2, "a_p95": 9})

    def test_pairs(self):
        with self.assertRaises(ValueError):
            by_order([trade(), trade(), trade(ms=100)])
        with self.assertRaises(ValueError):
            by_order([trade(), trade(ms=100), trade(300, ms=1000)])
        s = pair_stats([(trade(), trade(200, 0)), (trade(300, 4), trade(300))])
        self.assertEqual((s["n_exact"], s["n_positive"]), (1, 0))
        self.assertEqual((s["fill_delta_lo"], s["fill_delta_hi"]), (F(-1, 2), F(-2, 5)))

    def test_threshold(self):
        for ticks, over in ((10, False), (11, True)):
            odd = dict(S, asks=[[1000000+ticks*100, 100]], bids=[[1000000-ticks*100, 100]])
            self.assertEqual(trade(100, ticks, arrival=odd)["certain10"], over)
        lo = trade(300, 100)
        hi = trade(500, 100, arrival=dict(S, asks=[[1010000, 500]], bids=[[990000, 500]]))
        self.assertEqual(threshold([lo, hi], lambda r: r["certain10"], lambda r: r["possible10"]),
                         ("UNKNOWN", 500, 300))


if __name__ == "__main__":
    unittest.main()
