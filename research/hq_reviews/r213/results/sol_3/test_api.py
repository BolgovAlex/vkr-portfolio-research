from decimal import Decimal
import unittest

from api import availability, feed, study


def packet(left_nav, left_cash, left_bounds, right_nav, right_cash, right_bounds):
    return {
        "left": {"book": "H", "nav3_usd": left_nav, "cash3_usd": left_cash},
        "right": {"book": "M", "nav3_usd": right_nav, "cash3_usd": right_cash},
        "levels": {
            str(rate): {"left_usd": dict(zip(("low", "high"), left_bounds)),
                        "right_usd": dict(zip(("low", "high"), right_bounds))}
            for rate in feed.RATES
        },
    }


class AvailabilityTests(unittest.TestCase):
    def test_zero_receipt_and_impossible_target(self):
        c = packet("100", "100", ("200", "200"), "100", "30", ("100", "100"))
        result = availability(c)
        cell = result["levels"]["10"]["100"]
        zero = {"low": "0.000000000000", "high": "0.000000000000"}
        self.assertEqual(cell["left"]["cash_usd"], cell["left"]["total_usd"])
        self.assertEqual(cell["left"]["due_usd"], zero)
        self.assertEqual(cell["left"]["withdrawals"]["100"]["required_fraction"], "0.000000000000000000")
        right = cell["right"]["withdrawals"]["100"]
        self.assertEqual(right["status"], "IMPOSSIBLE")
        self.assertIsNone(right["required_fraction"])
        self.assertEqual(right["short_after_usd"], {"low": "0.769300000000", "high": "0.769300000000"})
        self.assertEqual(result["settlement_timing_status"], "UNKNOWN")

    def test_exact_contact_is_not_a_strict_switch(self):
        c = packet("3", "1", ("100", "100"), "3", "2", ("100", "100"))
        result = availability(c)
        ordering = result["extra"]["0"]
        self.assertEqual((ordering["status"], ordering["zero_order"], ordering["one_order"]),
                         ("TOUCH", "RIGHT", "EQUAL"))
        self.assertEqual(ordering["equal_fraction"], {"low": "1.000000000000", "high": "1.000000000000"})
        self.assertEqual(result["levels"]["0"]["0"]["left"]["withdrawals"]["100"]["required_fraction"],
                         "1.000000000000000000")

    def test_common_fraction_strict_switch_with_capital_range(self):
        c = packet("100", "80", ("100", "110"), "200", "40", ("200", "220"))
        result = availability(c)
        ordering = result["extra"]["0"]
        self.assertEqual((ordering["status"], ordering["zero_order"], ordering["one_order"]),
                         ("SWITCH", "LEFT", "RIGHT"))
        self.assertIsNone(ordering["threshold_fraction"])
        self.assertEqual(ordering["equal_fraction"], {"low": "0.230769230769", "high": "0.347826086957"})
        left = result["levels"]["0"]["0"]["left"]
        self.assertEqual(left["withdrawals"]["80"]["required_fraction"], "0.000000000000000000")
        self.assertEqual(left["cash_at_half_receipt_usd"], {"low": "90.000000000000", "high": "99.000000000000"})

    def test_equal_cash_weights_keep_each_order_constant(self):
        c = packet("3", "1", ("100", "110"), "6", "2", ("105", "115"))
        ordering = availability(c)["extra"]["10"]
        self.assertEqual((ordering["status"], ordering["zero_order"], ordering["one_order"]),
                         ("NO_SWITCH", "UNKNOWN", "UNKNOWN"))

    def test_missing_one_book_retains_the_other(self):
        c = packet("100", None, ("100", "110"), "200", "40", ("200", "220"))
        result = availability(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["extra"]["10"]["status"], "UNKNOWN")
        self.assertIsNone(result["levels"]["10"]["0"]["left"]["cash_usd"])
        self.assertEqual(result["levels"]["10"]["0"]["right"]["status"], "OK")

    def test_archive_primary_and_panel(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(len(report["cases"]), 6)
        for case in report["cases"].values():
            self.assertEqual(set(case["levels"]), set(map(str, feed.RATES)))
            for levels in case["levels"].values():
                self.assertEqual(set(levels), set(map(str, feed.SLIPS)))

        main = report["cases"]["STRICT/H-M"]["levels"]["10"]["0"]
        self.assertEqual(main["left"]["withdrawals"]["100"]["status"], "IMPOSSIBLE")
        self.assertTrue(Decimal("68998.34") < Decimal(main["left"]["cash_usd"]["low"]) < Decimal("68998.35"))
        self.assertEqual(main["left"]["withdrawals"]["80"]["required_fraction"], "0.752341836563903564")
        self.assertEqual(main["right"]["withdrawals"]["80"]["required_fraction"], "0.752341836563903134")
        ordering = report["cases"]["FLAT/B-H"]["extra"]["10"]
        self.assertEqual((ordering["status"], ordering["zero_order"], ordering["one_order"]),
                         ("SWITCH", "LEFT", "RIGHT"))
        self.assertEqual(ordering["equal_fraction"], {"low": "0.314121953530", "high": "0.314294677028"})

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertEqual(panel["rows"][0][0], "STRICT H")
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        self.assertTrue(2 <= len(panel["rows"]) <= 12)
        self.assertTrue(all(type(cell) is str for row in [panel["columns"], *panel["rows"]] for cell in row))
        self.assertTrue(all(len(row) == len(panel["columns"]) for row in panel["rows"]))
