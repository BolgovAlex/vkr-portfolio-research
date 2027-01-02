from fractions import Fraction
import unittest

from api import feed, settlement, study


def packet():
    usd = feed.USD
    stress = {}
    for bp in feed.LEVELS:
        buy = 40 * usd if bp >= 5 else 0
        sale = (20 if bp >= 10 else 10 if bp >= 5 else 0) * usd
        pending = 13 * usd if bp >= 5 else 0
        remaining = 50 * usd - buy - sale
        stress[str(bp)] = dict(buy=buy, sale=sale, pending=pending, remaining=remaining, deficit=max(0, -remaining))
    return {
        "book": "B", "signal": "2020-05-29", "execution": "2020-06-01", "phase": "MODEL",
        "end": "2020-06-30", "settled": "2020-07-02",
        "cash": 200 * usd, "reserve": 150 * usd, "slack": 50 * usd,
        "pending": 0, "rights": 16 * usd, "buy_debit": 120 * usd, "after_buys": 80 * usd,
        "sale_net": 70 * usd, "paid": 5 * usd, "earned": 7 * usd,
        "end_cash": 85 * usd, "rights_end": 18 * usd, "stress": stress,
    }


class SettlementTests(unittest.TestCase):
    def test_unsettled_adjustment_and_two_errors_are_separate(self):
        result = settlement(packet())
        usd = feed.USD
        self.assertEqual((result["status"], result["end_phase"]), ("OK", "PLAN_CLOSE_3"))
        self.assertEqual((result["after_buys"], result["end_cash"]), (80 * usd, 85 * usd))
        self.assertEqual((result["sale_credited_by_end"], result["pending_end"]), (0, 70 * usd))
        self.assertEqual((result["first_short_bp"], result["slack10"]), (10, -10 * usd))
        self.assertEqual(result["stress10"]["pending"], 13 * usd)
        self.assertEqual(result["premature_sale"]["wrong_slack10"], 60 * usd)
        self.assertEqual(result["premature_rights"]["wrong_slack10"], 6 * usd)
        self.assertTrue(result["premature_sale"]["masks_short10"])
        self.assertTrue(result["premature_rights"]["masks_short10"])

    def test_sale_available_on_closing_date_and_missing_due_date(self):
        original = packet()
        original["settled"] = original["end"]
        original["end_cash"] += original["sale_net"]
        result = settlement(original)
        self.assertEqual((result["sale_credited_by_end"], result["pending_end"]), (original["sale_net"], 0))

        original["settled"] = None
        result = settlement(original)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertIsNone(result["sale_credited_by_end"])
        self.assertEqual(result["slack10"], -10 * feed.USD)

    def test_impossible_early_credit_stops_cash_reconciliation(self):
        original = packet()
        original["end_cash"] += original["sale_net"]
        with self.assertRaisesRegex(ValueError, "^STOP"):
            settlement(original)

    def test_archive_reserves_and_panel(self):
        report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(len(report["cases"]), 36)
        summary = report["summary"]["by_book"]
        b = summary["B"]
        self.assertEqual(b["buffer10"], 424_978_762)
        self.assertEqual(Fraction(b["buffer10_bp_initial"]), Fraction(424_978_762, 10_000_000))
        self.assertEqual(b["critical_signal10"], "2020-11-30")
        self.assertEqual(len(b["short_signals10"]), 4)
        self.assertEqual(b["critical_extra10"]["buy"], 400_540_126)
        self.assertEqual(b["critical_extra10"]["sale"], 341_137_628)
        self.assertEqual(b["buffer_attribution10"]["buy_min"], 83_841_134)
        self.assertEqual(b["buffer_attribution10"]["sale_min"], 24_438_636)
        self.assertEqual(b["errors"]["premature_sale"]["masked_signals10"], b["short_signals10"])
        self.assertEqual(b["errors"]["premature_rights"]["masked_signals10"], ["2020-04-30", "2020-10-30"])
        november = report["cases"]["B/2020-11-30"]
        self.assertEqual((november["settled"], november["end_cash"]), ("2020-12-04", 68_470_733_814))
        self.assertEqual((summary["H"]["buffer10"], summary["M"]["buffer10"]), (0, 0))

        panel = report["panel"]
        self.assertEqual(set(panel), {"title", "answer", "note", "columns", "rows"})
        self.assertTrue(all(isinstance(panel[key], str) for key in ("title", "answer", "note")))
        self.assertEqual(len(panel["rows"]), 4)
        self.assertTrue(2 <= len(panel["columns"]) <= 6)
        for row in [panel["columns"], *panel["rows"]]:
            self.assertEqual(len(row), len(panel["columns"]))
            self.assertTrue(all(isinstance(cell, str) for cell in row))
        self.assertEqual(panel["rows"][-1][-1], "424,98")
