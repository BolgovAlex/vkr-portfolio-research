from decimal import Decimal
import unittest

from api import bridge, feed, study


def packet():
    return {
        "months": 12,
        "books": {
            name: {"nav_usd": "100000", "fees_usd": "250", "sell_usd": "1000", "exit_usd": "800",
                   "turnover": "1", "costs": {"FREE": {"nav": "100500"}}}
            for name in feed.BOOKS
        },
        "direct": {
            pair: {"components": {"total_bps": "0", "fee_bps": "-100" if pair == "H-M" else "0",
                                  "equity_share_bps": "100" if pair == "H-M" else "0", "selection_bps": "0"}}
            for pair in feed.DIRECT
        },
    }


class BridgeTests(unittest.TestCase):
    def test_equal_capitals_keep_cancelling_components_and_reverse_leg(self):
        result = bridge(packet())
        hm = result["pairs"]["H-M"]
        self.assertEqual(hm["logmean_usd"], "100000")
        self.assertEqual((hm["delta_usd"], hm["total_log_bp"], hm["usd_residual"]), ("0", "0", "0"))
        self.assertEqual((hm["fee_usd"], hm["equity_usd"]), ("-1000", "1000"))
        me = result["pairs"]["M-E"]
        self.assertEqual(me["route"], {"H-E": 1, "H-M": -1})
        self.assertEqual((me["fee_log_bp"], me["equity_log_bp"]), ("100", "-100"))

    def test_zero_sales_and_missing_component_preserve_known_fields(self):
        c = packet()
        c["books"]["M"].update(sell_usd="0", exit_usd="0")
        c["direct"]["B-H"]["components"]["selection_bps"] = None
        result = bridge(c)
        book = result["books"]["M"]
        self.assertIsNone(book["exit_share_of_sell"])
        self.assertEqual(book["free_loss_usd"], "500")
        bm = result["pairs"]["B-M"]
        self.assertEqual(bm["status"], "UNKNOWN")
        self.assertIsNone(bm["selection_usd"])
        self.assertEqual(bm["fee_usd"], "-1000")
        self.assertEqual(bm["delta_usd"], "0")

    def test_inconsistent_route_log_stops(self):
        c = packet()
        c["direct"]["B-H"]["components"]["total_bps"] = "1"
        with self.assertRaisesRegex(ValueError, "^STOP"):
            bridge(c)

    def test_archive_primary_and_both_dollar_scales(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(set(report["cases"]), {"STRICT", "FLAT"})
        strict, flat = (report["cases"][period] for period in ("STRICT", "FLAT"))
        self.assertEqual(set(strict["pairs"]), set(feed.PAIRS))
        bm = strict["pairs"]["B-M"]
        self.assertEqual(Decimal(bm["delta_usd"]), Decimal("-77227.08710308222"))
        self.assertEqual(Decimal(bm["total_log_bp"]), Decimal("-2258.2262326032930"))
        self.assertEqual(Decimal(bm["paid_delta_usd"]), Decimal("-1473.039106695301"))
        self.assertEqual(Decimal(bm["free_loss_delta_usd"]), Decimal("-2555.14213714764"))
        self.assertEqual(bm["direct_components_status"], "UNKNOWN")
        scales = bm["via_h"]
        self.assertEqual(scales["selection_exceeds_shortfall"], {"pair_scale": True, "own_scales": True})
        self.assertEqual(Decimal(bm["selection_usd"]).quantize(Decimal("0.01")), Decimal("-119933.81"))
        self.assertEqual(Decimal(scales["own_scales_usd"]["selection_usd"]).quantize(Decimal("0.01")),
                         Decimal("-122169.98"))
        for method in (bm, scales["own_scales_usd"]):
            total = sum(Decimal(method[key]) for key in ("fee_usd", "equity_usd", "selection_usd"))
            self.assertLessEqual(abs(total - Decimal(bm["delta_usd"])), Decimal("0.00001"))
        self.assertLess(Decimal(strict["pairs"]["H-M"]["selection_log_bp"]), 0)
        self.assertGreater(Decimal(flat["pairs"]["H-M"]["selection_log_bp"]), 0)

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(panel["rows"][0][0:2], ["STRICT B-M", "-77 227,09"])
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(2 <= len(panel["rows"]) <= 12)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
