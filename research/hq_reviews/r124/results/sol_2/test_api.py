import copy
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from api import FIELDS, series, tape, window


FIRST = "1996-12-31"
DATES = tape.dates(FIRST)
WINDOW = DATES[-62:-2]


def record(day, ticker, values, observed=True):
    return dict(day=day, ticker=ticker, observed=observed, values=values)


class CalendarTests(unittest.TestCase):
    def test_exact_months_leap_dates_and_previous_month(self):
        self.assertEqual(window(DATES, FIRST), WINDOW)
        self.assertEqual(window(DATES[-62:], FIRST), WINDOW)
        self.assertEqual((WINDOW[0], WINDOW[-1]), ("1991-11-29", "1996-10-31"))
        self.assertIn("1992-02-28", WINDOW)
        self.assertIn("1996-02-29", WINDOW)
        self.assertNotIn("1996-11-29", WINDOW)
        self.assertNotIn(FIRST, WINDOW)

    def test_no_intended_signal_date_or_future_in_prefix(self):
        for days, asof in ((DATES, DATES[-2]), (DATES[:-1], FIRST), (DATES, "1996-12-30")):
            with self.subTest(asof=asof), self.assertRaisesRegex(ValueError, "точной датой"):
                window(days, asof)

    def test_missing_month_in_window_or_within_lag(self):
        for missing in (DATES[-62], WINDOW[30], DATES[-2]):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "Неполный календарь"):
                window([day for day in DATES if day != missing], FIRST)

    def test_bad_order_duplicate_month_and_noncanonical_date(self):
        cases = (
            [*DATES[:-2], DATES[-3], FIRST],
            [*DATES[:-4], DATES[-3], DATES[-4], *DATES[-2:]],
            [*DATES[:-2], "19961129", FIRST],
        )
        for days in cases:
            with self.subTest(last_four=days[-4:]), self.assertRaises(ValueError):
                window(days, FIRST)

    def test_gap_strictly_before_required_prefix_is_irrelevant(self):
        self.assertEqual(window(DATES[:1] + DATES[2:], FIRST), WINDOW)


class SeriesTests(unittest.TestCase):
    def setUp(self):
        self.rows = {day: {} for day in WINDOW}
        for index, values, observed in (
            (0, dict.fromkeys(FIELDS, 0), False),
            (2, dict.fromkeys(FIELDS), True),
            (3, dict.fromkeys(FIELDS) | {FIELDS[0]: 0}, True),
        ):
            day = WINDOW[index]
            self.rows[day]["X-200312"] = record(day, "X-200312", values, observed)
        self.rows[WINDOW[1]]["X"] = record(WINDOW[1], "X", dict.fromkeys(FIELDS, 1))

    def test_outside_empty_partial_and_full_keep_zero_and_identity(self):
        rows = series(WINDOW, self.rows, "X-200312")
        self.assertEqual(len(rows), 60)
        self.assertTrue(all(set(row) == {"day", "ticker", "state", "observed", "values"} for row in rows))
        self.assertEqual([row["day"] for row in rows], WINDOW)
        self.assertEqual([row["state"] for row in rows[:5]], ["FULL", "OUTSIDE", "EMPTY", "PARTIAL", "OUTSIDE"])
        self.assertIs(rows[0]["observed"], False)
        self.assertEqual(set(rows[0]["values"].values()), {0})
        self.assertEqual(rows[1], dict(day=WINDOW[1], ticker="X-200312", state="OUTSIDE", observed=None, values=None))
        self.assertIs(rows[2]["observed"], True)
        self.assertEqual(set(rows[2]["values"].values()), {None})
        self.assertEqual(rows[3]["values"][FIELDS[0]], 0)

    def test_enriched_input_and_returned_values_are_independent(self):
        self.rows[WINDOW[3]]["X-200312"]["sources"] = dict.fromkeys(FIELDS, "early")
        original = copy.deepcopy(self.rows)
        returned = series(WINDOW, self.rows, "X-200312")
        returned[0]["values"][FIELDS[0]] = 42
        self.assertEqual(self.rows, original)

    def test_only_exact_window_dates_accept_empty_slices(self):
        for invalid in (
            {day: rows for day, rows in self.rows.items() if day != WINDOW[0]},
            self.rows | {FIRST: {}},
        ):
            with self.assertRaisesRegex(ValueError, "Набор дат"):
                series(WINDOW, invalid, "X-200312")
        discontinuous = [*WINDOW[:-1], DATES[-2]]
        with self.assertRaisesRegex(ValueError, "60 последовательных"):
            series(discontinuous, self.rows, "X-200312")

    def test_rejects_bad_row_even_for_a_different_ticker(self):
        row = self.rows[WINDOW[1]]["X"]
        for invalid in (row | {"day": FIRST}, row | {"ticker": "OTHER"}, row | {"observed": 1}):
            with self.subTest(fields=sorted(invalid)):
                rows = self.rows | {WINDOW[1]: {"X": invalid}}
                with self.assertRaises(ValueError):
                    series(WINDOW, rows, "X-200312")

    def test_rejects_missing_field_and_invalid_number(self):
        original = self.rows[WINDOW[0]]["X-200312"]
        bad_values = [{field: 1 for field in FIELDS[1:]}]
        bad_values += [original["values"] | {FIELDS[0]: value} for value in ("UNKNOWN", True, float("nan"))]
        for values in bad_values:
            with self.subTest(values=values), self.assertRaises(ValueError):
                row = original | {"values": values}
                series(WINDOW, self.rows | {WINDOW[0]: {"X-200312": row}}, "X-200312")

    def test_import_under_an_arbitrary_name_and_pure_functions(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из чистой функции")):
            self.assertEqual(api.window(DATES, FIRST), WINDOW)
            self.assertEqual(api.series(WINDOW, self.rows, "X-200312")[0]["state"], "FULL")
