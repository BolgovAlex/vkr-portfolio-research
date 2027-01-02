"""Авторские проверки издержек, границы 10 б.п. и отдельного учета кассы"""

from fractions import Fraction
import unittest

from api import market, study


def exact_buy(key, n, vwap, spread):
    p, q, m = Fraction(vwap), 1, 100
    spread = Fraction(spread)
    depth = p - m - spread
    fee = Fraction(3, 10000) * p
    values = {
        "case_id": key, "symbol": "TEST", "side": "BUY", "delay_ms": 0, "offset_bp": 10,
        "status": "FULL" if n == q else "PARTIAL", "scope": "COMPLETE",
        "shares": n, "q_lo": q, "q_hi": q,
        "signal_mid_usd": m, "arrival_mid_usd": m, "vwap_usd": p,
        "movement_usd": 0, "spread_usd": spread, "depth_usd": depth, "fee_usd": fee,
        "total_usd": spread + depth + fee,
        "a_bp": 100 * (p - m), "p_bp": 100 * (p - m), "t_bp": 100 * (p - m + fee),
    }
    return {key: str(value) for key, value in values.items()}


def limited_order():
    values = {
        "id": "TEST/USD10000", "mode": "USD10000", "symbol": "TEST", "side": "BUY",
        "shares": 10, "mid2": 20000, "nominal2": 200000, "lo": 10, "hi": 10,
        "short_lo2": 0, "short_hi2": 0, "status": "PASS",
        "cash_cut": 1, "affordable": 9, "reserve_breach": "FEE",
        "funded_lo": 9, "funded_hi": 9, "funded_status": "FAIL", "loss": "NO_NEXT",
    }
    return {key: str(value) for key, value in values.items()}


class MarketTest(unittest.TestCase):
    def test_published_numbers_and_panel(self):
        r = study()
        self.assertEqual(set(r), {"cases", "summary", "panel"})
        self.assertEqual(r["summary"]["status"], "PASS")
        trades = r["summary"]["R186"]
        self.assertEqual((trades["variants"], trades["exact_positive"]), (2592, 2313))
        self.assertEqual(trades["counts"], {"FULL": 2025, "PARTIAL": 288, "REJECT": 28, "UNKNOWN": 251})
        self.assertEqual(
            [trades["threshold"][k] for k in ("arrival_over", "full_over", "missed", "missed_before_fee", "missed_only_with_fee")],
            [1, 57, 56, 19, 37],
        )
        delayed = r["cases"]["delays"]["1000"]
        self.assertEqual(Fraction(delayed["cost_usd"]["movement"]), Fraction("-2193.77"))
        self.assertEqual(Fraction(delayed["cost_usd"]["total"]), Fraction("32035.471456"))
        self.assertEqual(Fraction(delayed["cost_bp"]["total"]),
                         10000 * Fraction(delayed["cost_usd"]["total"]) / Fraction(delayed["nominal_usd"]))
        self.assertEqual(r["cases"]["examples"]["BUY"]["filled_shares"], 1196)
        self.assertEqual(r["cases"]["examples"]["SELL"]["filled_shares"], 10000)

        low, high = (r["cases"]["sizes"][mode] for mode in ("USD10000", "USD100000"))
        self.assertEqual([x["original"]["counts"]["PASS"] for x in (low, high)], [68, 54])
        self.assertEqual([x["cash"]["original_target_counts"]["PASS"] for x in (low, high)], [62, 29])
        self.assertEqual([x["loss"]["counts"]["FAIL"] for x in (low, high)], [2, 3])
        self.assertEqual([x["loss"]["with_next_mark"] for x in (low, high)], [66, 66])
        self.assertEqual((high["original"]["short_lo2"], high["original"]["short_hi2"]), (91908740, 217055731))

        panel = r["panel"]
        self.assertEqual(set(panel), {"title", "answer", "columns", "rows", "note"})
        self.assertEqual((len(panel["columns"]), len(panel["rows"])), (6, 3))
        self.assertTrue(all(len(row) == len(panel["columns"]) and all(isinstance(s, str) for s in row)
                            for row in panel["rows"]))
        self.assertEqual([row[-1] for row in panel["rows"]], ["5,78", "5,68", "5,20"])

    def test_equal_limit_and_visible_only_rows(self):
        equal_arrival = exact_buy("A", 5, "100.1", "0.02")
        equal_full = exact_buy("T", 1, Fraction(1001000, 10003), "0.02")
        visible = {"case_id": "V", "delay_ms": "0", "status": "UNKNOWN",
                   "shares": "10", "q_lo": "1", "q_hi": "10", "total_usd": "900"}
        refused = {"case_id": "R", "delay_ms": "1000", "status": "REJECT",
                   "shares": "10", "q_lo": "0", "q_hi": "0", "total_usd": ""}
        delays = market([equal_arrival, equal_full, visible, refused], [])["delays"]
        x = delays["0"]
        self.assertEqual((x["variants"], x["exact_positive"], x["nominal_usd"]), (3, 2, "200"))
        self.assertEqual(x["counts"], {"FULL": 1, "PARTIAL": 1, "REJECT": 0, "UNKNOWN": 1})
        self.assertEqual((x["threshold"]["arrival_over"], x["threshold"]["full_over"], x["threshold"]["missed"]),
                         (0, 1, 1))
        self.assertEqual(Fraction(x["cost_usd"]["total"]), Fraction("0.23003"))
        self.assertEqual(delays["1000"]["counts"]["REJECT"], 1)
        self.assertIsNone(delays["1000"]["cost_bp"]["total"])

    def test_cash_cap_keeps_its_own_denominator(self):
        orders = [limited_order()]
        rows = [exact_buy("A", 1, "100.1", "0.02")]
        s = market(rows, orders)["sizes"]["USD10000"]
        self.assertEqual(s["original"]["counts"]["PASS"], 1)
        self.assertEqual(s["cash"]["affordable"], 9)
        self.assertEqual(s["cash"]["original_target_counts"]["FAIL"], 1)
        self.assertEqual(s["cash"]["clipped_target_counts"]["PASS"], 1)
        self.assertEqual(s["loss"]["counts"]["NO_NEXT"], 1)
        self.assertIsNone(s["loss"]["breach_fraction_lo"])

        orders[0]["funded_status"] = "PASS"
        stopped = market(rows, orders)
        self.assertEqual(stopped["inputs"]["R207"]["status"], "STOP")
        self.assertEqual(stopped["delays"]["0"]["exact_positive"], 1)


if __name__ == "__main__":
    unittest.main()
