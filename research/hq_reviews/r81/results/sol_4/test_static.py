import csv
import unittest
from pathlib import Path

from adapter import calendar_index
from static import _active_closes, _day_wait, _one_share, static_analysis


ROOT = Path(__file__).resolve().parents[5]
PANEL = ROOT / "research/hq_reviews/r80/panel"
SCHEDULE = ROOT / "research/hq_reviews/r81/shared/schedule.csv"


def _read(path):
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


class StaticAnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analysis = static_analysis(
            _read(PANEL / "calendar.csv"),
            {year: _read(PANEL / f"closes_{year}.csv") for year in ("2019", "2020", "2021")},
            _read(SCHEDULE),
        )

    def test_years_and_prices_keep_distinct_denominators(self):
        by_year = self.analysis["summary"]["by_year"]
        for year, known, unknown, outside_known in (("2019", 4024, 8, 48), ("2020", 4029, 3, 48), ("2021", 4023, 9, 47)):
            with self.subTest(year=year):
                row = by_year[year]
                self.assertEqual((row["transitions"], row["active_keys"], row["conditional_prices"], row["unknown_prices"]),
                                 (252, 4032, known, unknown))
                self.assertEqual((row["release_in_start_dates"], row["release_outside_dates"], row["release_outside_keys"],
                                  row["conditional_outside_keys"]), (249, 3, 48, outside_known))
                self.assertEqual((row["calendar_flag_difference_dates"], row["release_vs_third_trading_different_dates"]), (2, 4))

    def test_settlement_holiday_and_weekend_in_2020(self):
        witness = self.analysis["summary"]["witnesses"]["2020"]["settlement_difference"]
        self.assertEqual((witness["date"], witness["settlement_date"], witness["release"],
                          witness["naive_third_trading_release"]), ("2020-11-10", "2020-11-13", "2020-11-16", "2020-11-13"))
        self.assertEqual((witness["elapsed_days"], witness["elapsed_sessions"], witness["weekend_off_days"],
                          witness["weekday_off_days"], witness["days_later_than_naive"]), (6, 4, 2, 0, 3))
        self.assertEqual((witness["close_cents"], witness["gross_micro"], witness["fee_micro"], witness["net_micro"]),
                         (2885, 28_850_000, 8655, 28_841_345))
        self.assertEqual((witness["usd_days"], witness["outside_usd_days_lower_bound"]), ("173.048070", None))

    def test_last_days_have_lower_bound_and_no_asserted_release(self):
        dates = {row["date"]: row for row in self.analysis["rows"]["settlement_dates.csv"]}
        for day, settlement, lower_days, lower_sessions in (("2020-12-28", "2020-12-30", 3, 3),
                ("2020-12-29", "OUTSIDE", 3, 2), ("2020-12-30", "OUTSIDE", 3, 1), ("2019-12-27", "2019-12-31", 5, 3)):
            with self.subTest(day=day):
                row = dates[day]
                self.assertEqual((row["settlement_date"], row["release"], row["elapsed_days"], row["elapsed_sessions"],
                                  row["lower_bound_days"], row["lower_bound_sessions"]),
                                 (settlement, "OUTSIDE", None, None, lower_days, lower_sessions))
        outside = self.analysis["summary"]["witnesses"]["2020"]["outside"]
        self.assertEqual((outside["usd_days"], outside["outside_usd_days_lower_bound"]), (None, "85.624305"))

    def test_unknown_price_at_boundary_keeps_timing_without_amounts(self):
        rows = [row for row in self.analysis["rows"]["one_share_2021.csv"]
                if row["price_status"] == "UNKNOWN" and row["release"] == "OUTSIDE"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertGreater(row["lower_bound_days"], 0)
        for field in ("close_cents", "gross_micro", "fee_micro", "net_micro", "usd_days", "outside_usd_days_lower_bound"):
            self.assertIsNone(row[field])

    def test_nontrading_settlement_can_advance_release(self):
        days = (("2020-12-31", "1", "1", "1"), ("2021-01-01", "1", "1", "0"),
                ("2021-01-02", "0", "1", "0"), ("2021-01-03", "0", "0", "0"),
                ("2021-01-04", "1", "1", "0"), ("2021-01-05", "1", "1", "0"), ("2021-01-06", "1", "1", "0"))
        scope = calendar_index("2021", [{"year": "2021", "date": d, "trading": t, "settlement": s, "signal": g}
                                        for d, t, s, g in days])
        result = _day_wait(scope, "2021-01-01", "2021-01-06")
        self.assertEqual((result["settlement_date"], result["release"], result["release_comparison"],
                          result["days_later_than_naive"], result["elapsed_sessions"]),
                         ("2021-01-04", "2021-01-05", "EARLIER", -1, 2))

    def test_duplicate_active_column_and_invalid_price_are_rejected(self):
        first = {"year": "2020", "date": "2020-01-02", "signal": "2019-12-31", "security_id": "X", "ordinal": "1"}
        with self.assertRaisesRegex(ValueError, "Неуникальные или неполные"):
            _active_closes("2020", [first, dict(first, security_id="Y")], {"2020-01-02": "2019-12-31"})
        with self.assertRaisesRegex(ValueError, "Неверная цена или статус"):
            _one_share(dict(first, status="CONDITIONAL", reason="OK", cents="0"), 4, 4)


if __name__ == "__main__":
    unittest.main()
