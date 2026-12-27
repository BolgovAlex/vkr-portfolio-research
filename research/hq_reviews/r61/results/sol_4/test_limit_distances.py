import csv
from fractions import Fraction
from math import ceil, floor
from pathlib import Path
import unittest

from limit_distances import limit_tables, prepare_distances


ROOT = Path(__file__).resolve().parents[5]


def source_row(symbol, mark, price, cohort="ACTIVE"):
    buy = floor(Fraction(21 * mark, 20)) if mark is not None else None
    sell = ceil(Fraction(19 * mark, 20)) if mark is not None else None
    d_buy = buy - price if buy is not None and price is not None else None
    d_sell = price - sell if sell is not None and price is not None else None

    def value(number):
        return "" if number is None else str(number)

    return {
        "signal": "2020-03-31", "execution": "2020-04-01", "security_id": f"FAKE.{symbol}",
        "symbol": symbol, "cohort": cohort, "status": "OK" if d_buy is not None else "UNKNOWN",
        "mark_cents": value(mark), "close_cents": value(price), "execution_cents": value(price),
        "buy_limit_cents": value(buy), "sell_limit_cents": value(sell),
        "buy_margin_cents": value(d_buy), "sell_margin_cents": value(d_sell),
        "buy_status": ("PASS" if d_buy >= 0 else "LIMIT_FAIL") if d_buy is not None else "UNKNOWN",
        "sell_status": ("PASS" if d_sell >= 0 else "LIMIT_FAIL") if d_sell is not None else "UNKNOWN",
    }


def annual(rows, side, cohort="ALL"):
    return [row for row in rows if row["scope"] == "ANNUAL" and row["side"] == side and row["cohort"] == cohort]


class LimitDistancesTests(unittest.TestCase):
    def test_limit_equality_is_pass_for_both_sides(self):
        _, checks = prepare_distances(source_row("A", 8000, 8000))
        for check in checks.values():
            self.assertEqual(check.cents, 400)
            self.assertEqual(check.bp, 500)
            self.assertEqual(check.outcome(500), "PASS")
            self.assertEqual(check.outcome(501), "LIMIT_FAIL")
        detail = limit_tables([source_row("A", 8000, 8000)])["limit_distances.csv"][0]
        self.assertEqual(detail["buy_first_failing_whole_cents"], 401)
        self.assertEqual(detail["sell_first_failing_whole_bp"], 501)

    def test_fractional_limit_equality_and_rounding_reclassify(self):
        raw = source_row("A", 101, 106)
        _, checks = prepare_distances(raw)
        buy = checks["buy"]
        self.assertEqual(buy.rounding_penalty, Fraction(1, 20))
        self.assertEqual(buy.cents, 0)
        self.assertEqual(buy.unrounded_bp, Fraction(250, 53))
        self.assertEqual(buy.outcome(Fraction(250, 53), unrounded=True), "PASS")
        self.assertEqual(buy.outcome(5, unrounded=True), "LIMIT_FAIL")
        self.assertEqual(buy.outcome(1), "LIMIT_FAIL")
        report = annual(limit_tables([raw])["limit_sensitivity.csv"], "buy")
        one = next(row for row in report if row["adverse_bp"] == 1)
        self.assertEqual((one["pass"], one["unrounded_pass"], one["rounding_only_refusals"]), (0, 1, 1))

    def test_cent_and_relative_boundaries_use_different_witnesses(self):
        rows = [source_row("B", 1001, 953), source_row("A", 101, 97), source_row("C", 1001, 953)]
        first = annual(limit_tables(rows)["first_limit_changes.csv"], "sell")[0]
        self.assertEqual(first["threshold_inclusive_cents"], 1)
        self.assertEqual(first["witness_symbols_cents"], "A")
        self.assertEqual(first["threshold_inclusive_bp"], Fraction(20000, 953))
        self.assertEqual(first["witness_symbols_bp"], "B|C")
        self.assertEqual(first["first_failing_whole_bp"], 21)

    def test_missing_price_is_excluded_from_known_denominator(self):
        rows = [source_row("A", 101, 107), source_row("B", 101, None, "OLD")]
        output = limit_tables(rows)
        old = annual(output["limit_sensitivity.csv"], "buy", "OLD")[0]
        total = annual(output["limit_sensitivity.csv"], "buy")[0]
        detail = [row for row in output["limit_distances.csv"] if row["cohort"] == "OLD"][0]
        self.assertEqual((old["keys"], old["known"], old["unknown"]), (1, 0, 1))
        self.assertIsNone(old["refusal_share_among_known"])
        self.assertEqual(total["refusal_share_among_known"], 1)
        self.assertIsNone(detail["buy_distance_bp"])
        self.assertEqual(detail["buy_rounding_penalty_cents"], Fraction(1, 20))
        self.assertEqual(detail["buy_status_25_bp"], "UNKNOWN")

    def test_conflicting_limit_and_duplicate_key_fail(self):
        source = source_row("A", 101, 106)
        malformed = dict(source, sell_limit_cents="95")
        with self.assertRaisesRegex(ValueError, "округленной формулой"):
            limit_tables([malformed])
        with self.assertRaisesRegex(ValueError, "повтор ключа"):
            limit_tables([source, source])

    def test_pinned_keys_and_first_zero_to_refusal(self):
        path = ROOT / "research/hq_reviews/r58/results/sol_4/output/limits.csv"
        with path.open(newline="", encoding="utf-8") as file:
            tables = limit_tables(list(csv.DictReader(file)))
        self.assertEqual(len(tables["limit_distances.csv"]), 490)
        summaries = tables["limit_sensitivity.csv"]
        self.assertEqual(len(summaries), 390)
        for side, expected in (("buy", (468, 21, 1)), ("sell", (476, 13, 1))):
            self.assertEqual(
                {(r["pass"], r["limit_fail"], r["unknown"]) for r in annual(summaries, side)}, {expected}
            )
        self.assertEqual(sum(r["rounding_only_refusals"] for r in summaries), 0)
        first = annual(tables["first_limit_changes.csv"], "sell")[0]
        self.assertEqual(first["threshold_inclusive_bp"], Fraction(120000, 4279))
        self.assertEqual(first["first_failing_whole_bp"], 29)
        self.assertEqual(first["witness_symbols_bp"], "PEG")


if __name__ == "__main__":
    unittest.main()
