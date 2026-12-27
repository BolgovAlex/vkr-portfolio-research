"""Граничные проверки сохраненных лимитов на вымышленных заявках"""

import unittest

from order_limits import order_limits


def order(security_id, close, limit, sent=1, filled=1):
    return {
        "model": "B",
        "signal": "2020-01-31",
        "execution": "2020-02-03",
        "security_id": security_id,
        "held": max(-sent, 0),
        "sent": sent,
        "filled": filled,
        "limit_cents": limit,
        "close_cents": close,
        "fee_micro": 0,
        "release": "",
        "required_exit": False,
    }


class OrderLimitsTest(unittest.TestCase):
    def test_exact_fraction_and_adverse_direction(self):
        results = order_limits([
            order("buy", 333, 334),
            order("sell", 333, 332, -1, -1),
            order("refused_buy", 333, 332, 1, 0),
            order("refused_sell", 333, 334, -1, 0),
        ])
        buy, sell, refused_buy, refused_sell = results["rows"]["orders.csv"]
        self.assertEqual((buy["side"], sell["side"]), ("BUY", "SELL"))
        self.assertEqual(buy["headroom_fraction"], "1/333")
        self.assertEqual(sell["headroom_bp"], "10000/333")
        self.assertEqual(sell["first_whole_refusal_bp"], 31)
        self.assertEqual(refused_buy["headroom_fraction"], "-1/333")
        self.assertEqual(refused_sell["headroom_bp"], "-10000/333")
        self.assertIsNone(refused_buy["first_whole_refusal_bp"])
        self.assertEqual(refused_sell["status_at_100bp"], "ORIGINAL_REFUSAL")
        self.assertEqual(results["summary"]["first_boundary_bp"], "10000/333")
        self.assertEqual(results["summary"]["changes_below_100bp"], 1)
        self.assertEqual(len(results["rows"]["order_limit_events.csv"]), 2)

    def test_boundary_equality_and_first_whole_step(self):
        results = order_limits([
            order("at_base_limit", 10_000, 10_000),
            order("at_one_bp", 10_000, 9_999, -1, -1),
            order("at_one_percent", 10_000, 10_100),
            order("above_one_percent", 10_000, 10_101),
        ])
        rows = results["rows"]["orders.csv"]
        self.assertEqual([row["first_whole_refusal_bp"] for row in rows], [1, 2, 101, 102])
        self.assertEqual(rows[2]["status_at_100bp"], "ELIGIBLE")
        events = results["rows"]["order_limit_events.csv"]
        self.assertEqual([row["boundary_bp"] for row in events], [0, 1, 100])
        self.assertEqual(events[0]["status_at_boundary"], "ELIGIBLE")
        self.assertEqual(events[0]["status_strictly_above_boundary"], "LIMIT_FAIL")
        self.assertTrue(events[1]["crossing_within_0_100bp"])
        self.assertFalse(events[2]["crossing_within_0_100bp"])
        self.assertEqual(results["summary"]["changed_orders_at_100bp"], 2)

    def test_nominal_denominator_uses_only_executed_quantity_of_same_side(self):
        results = order_limits([
            order("buy_near", 10_000, 10_005, 3, 2),
            order("buy_far", 60_000, 61_000),
            order("buy_refused", 80_000, 70_000, 1, 0),
            order("sell_near", 20_000, 19_997, -1, -1),
        ])
        thresholds = {
            (row["side"], row["threshold_bp"]): row
            for row in results["rows"]["order_limit_thresholds.csv"]
        }
        row = thresholds["BUY", 5]
        self.assertEqual(row["executed_orders"], 2)
        self.assertEqual(row["executed_nominal_micro"], 800_000_000)
        self.assertEqual(row["at_or_below_threshold_orders"], 1)
        self.assertEqual(row["at_or_below_threshold_nominal_micro"], 200_000_000)
        self.assertEqual(row["at_or_below_threshold_nominal_share"], "1/4")
        self.assertEqual(row["new_refusals_at_threshold"], 0)
        self.assertEqual(thresholds["BUY", 10]["new_refusals_at_threshold"], 1)
        self.assertEqual(thresholds["SELL", 5]["at_or_below_threshold_nominal_share"], 1)

    def test_no_fills_does_not_invent_zero_nominal_share_or_boundaries(self):
        results = order_limits([order("refused", 100, 99, 1, 0)])
        self.assertIsNone(results["summary"]["first_boundary_bp"])
        self.assertIsNone(results["summary"]["by_side"]["BUY"]["headroom_le_100bp_nominal_share"])
        self.assertEqual(results["rows"]["order_limit_events.csv"], [])


if __name__ == "__main__":
    unittest.main()
