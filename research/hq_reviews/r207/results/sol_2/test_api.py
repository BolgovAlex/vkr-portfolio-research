from pathlib import Path
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import render, report, ticket
from r207 import feed


def plan(side="BUY", mode="USD10000"):
    buy = side == "BUY"
    return feed.plan({
        "signal_id": "AMZN-36000-" + side, "symbol": "AMZN", "side": side, "d": 1 if buy else -1,
        "signal_ns": 36000 * 10**9, "mid2": 44852, "p0": 22435 if buy else 22417,
        "safe": 22441 if buy else 22411,
    }, mode)


def snapshot(p, delay, q0, lo, visible_hi, hi):
    return {
        **{key: p[key] for key in ("signal_id", "symbol", "side", "d", "signal_ns", "mid2", "p0", "safe")},
        "delay_ms": delay, "arrival_ns": p["signal_ns"] + delay * 10**6, "shares": 10000,
        "q0": q0, "lo": lo, "visible_hi": visible_hi, "hi": hi,
    }


class OwnerReportTests(unittest.TestCase):
    def test_signal_truncates_nominal_and_adds_commission_to_reserve(self):
        with patch.object(feed, "arrivals", side_effect=AssertionError):
            r = ticket(plan())
        self.assertEqual((r["shares"], r["nominal2"]), (44, 1973488))
        self.assertEqual((r["limit_fee_micros"], r["reserve_micros"]), (2962212, 9877002212))
        self.assertNotIn("delays", r)
        self.assertIn("Предельный резерв на всю покупку 9 877,002212 USD", render(r))

    def test_capped_prefix_and_independent_worst_delay_minima(self):
        p = plan()
        rows = [
            snapshot(p, 0, 30, 80, 140, 160),
            snapshot(p, 100, 12, 28, 37, 50),
            snapshot(p, 1000, 16, 32, 35, 39),
        ]
        with patch.object(feed, "sections", side_effect=AssertionError):
            r = report(p, rows)
        self.assertEqual([x["status"] for x in r["delays"]], ["PASS", "UNKNOWN", "FAIL"])
        self.assertEqual((r["lo"], r["hi"], r["base"], r["status"]), (28, 39, 12, "FAIL"))
        self.assertEqual((r["lo_delays_ms"], r["hi_delays_ms"]), ([100], [1000]))
        self.assertEqual((r["short_lo2"], r["short_hi2"], r["base_short2"]), (224260, 717632, 1435264))
        self.assertEqual(rows[0]["shares"], 10000)
        self.assertIn("гарантировано 28, возможно до 39", render(r))

    def test_unknown_tail_and_known_zero_are_different(self):
        p = plan()
        tail = report(p, [snapshot(p, d, 0, 0, 10, 60) for d in feed.DELAYS])
        zero = report(p, [snapshot(p, d, 0, 0, 0, 0) for d in feed.DELAYS])
        self.assertEqual((tail["lo"], tail["visible_hi"], tail["hi"], tail["status"]), (0, 10, 44, "UNKNOWN"))
        self.assertEqual((zero["lo"], zero["hi"], zero["status"]), (0, 0, "FAIL"))

    def test_shorter_fixed_dollar_order_can_have_proven_full_size(self):
        fixed = plan(mode="Q2000")
        rows = [snapshot(fixed, d, 115, 119, 398, 398) for d in feed.DELAYS]
        self.assertEqual(report(fixed, rows)["status"], "FAIL")
        shorter = report(plan(), rows)
        self.assertEqual((shorter["shares"], shorter["lo"], shorter["hi"], shorter["status"]), (44, 44, 44, "PASS"))

    def test_sale_has_conditional_receivable_at_limit(self):
        r = ticket(plan("SELL"))
        self.assertEqual(r["reserve_micros"], 0)
        self.assertEqual(r["sale_net_at_limit_micros"], 9857881748)
        self.assertIn("выручка к расчету", render(r))

    def test_substituted_arrival_time_or_unsafe_price_stops(self):
        p = plan()
        rows = [snapshot(p, d, 0, 0, 0, 0) for d in feed.DELAYS]
        rows[1]["arrival_ns"] += 1
        with self.assertRaisesRegex(ValueError, "STOP время"):
            report(p, rows)
        with self.assertRaisesRegex(ValueError, "STOP ценовой бюджет"):
            ticket(dict(p, safe=22460))


if __name__ == "__main__":
    unittest.main()
