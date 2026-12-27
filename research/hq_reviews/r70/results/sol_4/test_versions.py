"""Проверки общего календаря, сторон и неполных архивных исходов"""

import unittest
from collections import Counter
from fractions import Fraction

from versions import ARCHIVE_END, END, MODELS, START, compare_versions


FIRST_EXECUTION = "2020-01-02"
SECOND_EXECUTION = "2020-01-03"


def old_order(security_id, sent, filled, limit_usd, price_usd, *, signal=START, execution=FIRST_EXECUTION):
    return {
        "year": 2020, "model": "B", "signal": signal, "execution": execution, "security_id": security_id,
        "side": "BUY" if sent > 0 else "SELL", "sent": sent, "filled": filled,
        "limit_usd": Fraction(limit_usd),
        "model_price_usd": Fraction(price_usd) if price_usd is not None else None,
        "outcome": "UNKNOWN" if filled is None else "FILLED",
    }


def new_order(security_id, sent, filled, limit_cents, price_cents):
    return {
        "model": "B", "signal": START, "execution": FIRST_EXECUTION, "security_id": security_id,
        "sent": str(sent), "filled": str(filled), "limit_cents": str(limit_cents), "close_cents": str(price_cents),
    }


def batch_rows(orders):
    sizes = Counter((row["model"], row["signal"], row["execution"]) for row in orders)
    return [
        {"model": model, "signal": signal, "execution": execution, "lines": str(size)}
        for (model, signal, execution), size in sizes.items()
    ]


class CompareVersionsTests(unittest.TestCase):
    def setUp(self):
        days = (START, FIRST_EXECUTION, SECOND_EXECUTION, END)
        self.old_calendars = {(2020, model): (*days, ARCHIVE_END) for model in MODELS}
        self.new_accounts = [{"model": model, "date": day} for model in MODELS for day in days]

    def compare(self, older, newer):
        return compare_versions(older, self.old_calendars, newer, batch_rows(newer), self.new_accounts)

    def test_exact_common_changes_with_numeric_denominators(self):
        older = [old_order("SYN.01", 10, 10, 110, 100)]
        newer = [new_order("SYN.01", 12, 12, 12000, 10495)]
        result = self.compare(older, newer)
        row, = result["rows"]["versions.csv"]
        counts = result["summary"]["overall"]
        self.assertEqual(row["presence"], "COMMON")
        self.assertEqual(row["sent_new_minus_old"], 2)
        self.assertEqual(row["filled_comparison"], "CHANGED")
        self.assertEqual(row["limit_usd_new_minus_old"], Fraction(10))
        self.assertEqual(row["model_price_usd_new_minus_old"], Fraction(99, 20))
        self.assertEqual(row["outcome_comparison"], "SAME")
        self.assertEqual(counts["model_price_usd_comparable_keys"], 1)
        self.assertEqual(counts["model_price_usd_changed_keys"], 1)
        self.assertEqual(counts["outcome_changed_keys"], 0)

    def test_turning_a_sale_into_a_purchase_yields_two_keys(self):
        older = [old_order("SYN.01", -2, -2, 100, 105)]
        newer = [new_order("SYN.01", 2, 2, 11000, 10500)]
        result = self.compare(older, newer)
        buy, sale = result["rows"]["versions.csv"]
        self.assertEqual((buy["side"], buy["presence"]), ("BUY", "NEW_ONLY"))
        self.assertEqual((sale["side"], sale["presence"]), ("SELL", "OLD_ONLY"))
        self.assertIsNone(buy["old_sent"])
        self.assertEqual(buy["sent_comparison"], "UNPAIRED")
        self.assertIsNone(sale["new_filled"])
        self.assertEqual(sale["filled_comparison"], "UNPAIRED")

    def test_archive_missing_fill_stays_unknown_with_explicit_new_refusal(self):
        older = [old_order("SYN.01", 7, None, 100, None)]
        newer = [new_order("SYN.01", 7, 0, 10000, 10500)]
        result = self.compare(older, newer)
        row, = result["rows"]["versions.csv"]
        counts = result["summary"]["overall"]
        self.assertEqual(row["old_outcome"], "UNKNOWN")
        self.assertIsNone(row["old_filled"])
        self.assertIsNone(row["old_model_price_usd"])
        self.assertEqual(row["new_outcome"], "REFUSED")
        self.assertEqual(row["new_limit_check"], "OUTSIDE_LIMIT")
        self.assertEqual(row["new_model_price_usd"], Fraction(105))
        self.assertEqual(row["new_price_role"], "MODEL_LIMIT_CHECK_PRICE")
        for field in ("filled", "model_price_usd", "outcome"):
            self.assertEqual(row[f"{field}_comparison"], "UNKNOWN")
            self.assertEqual(counts[f"{field}_comparable_keys"], 0)
        self.assertEqual(counts["old_unknown_new_refused_keys"], 1)

    def test_observed_archive_fill_and_new_model_refusal_are_comparable(self):
        older = [old_order("SYN.01", 7, 7, 100, 100)]
        newer = [new_order("SYN.01", 7, 0, 10000, 10100)]
        result = self.compare(older, newer)
        row, = result["rows"]["versions.csv"]
        self.assertEqual(row["old_limit_check"], "WITHIN_LIMIT")
        self.assertEqual(row["outcome_comparison"], "CHANGED")
        self.assertEqual(row["filled_new_minus_old"], -7)
        self.assertEqual(row["model_price_usd_new_minus_old"], Fraction(1))
        self.assertEqual(result["summary"]["overall"]["common_keys_with_two_fill_prices"], 0)

    def test_archive_price_cannot_be_substituted_for_missing_fill(self):
        older = [old_order("SYN.01", 7, None, 100, 105)]
        with self.assertRaisesRegex(ValueError, "цена исполнения требует строки исполнения"):
            self.compare(older, [])

    def test_excludes_final_archive_date_and_detects_missing_shared_session(self):
        older = [old_order("SYN.01", 7, 7, 100, 99, signal=END, execution=ARCHIVE_END)]
        result = self.compare(older, [])
        self.assertEqual(result["rows"]["versions.csv"], [])
        self.assertEqual(result["summary"]["archive_order_keys_after_common_end"], 1)
        self.assertEqual(result["summary"]["last_common_date"], END)
        self.new_accounts.remove({"model": "H", "date": FIRST_EXECUTION})
        with self.assertRaisesRegex(ValueError, "Календари версий расходятся H"):
            self.compare(older, [])

    def test_duplicate_order_and_wrong_batch_size_stop_comparison(self):
        base = new_order("SYN.01", 7, 7, 10000, 10000)
        with self.assertRaisesRegex(ValueError, "Повтор или недопустимый ключ заявки"):
            self.compare([], [base, base])
        batches = batch_rows([base])
        batches[0]["lines"] = "2"
        with self.assertRaisesRegex(ValueError, "Число строк новой версии расходится"):
            compare_versions([], self.old_calendars, [base], batches, self.new_accounts)


if __name__ == "__main__":
    unittest.main()
