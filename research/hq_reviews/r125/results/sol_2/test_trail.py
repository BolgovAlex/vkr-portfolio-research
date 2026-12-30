import copy
import importlib.util
import unittest
from calendar import monthrange
from pathlib import Path
from unittest.mock import patch

from api import trail, window_pairs
from study import CBE, TARGET_START, check_first_window, index_pairs, pair_timing, pairs, public_status


def sample_calendar():
    days = []
    for offset in range(66):
        year, month = divmod(1991 * 12 + offset, 12)
        month += 1
        day = monthrange(year, month)[1]
        days.append(f"{year:04d}-{month:02d}-{day:02d}")
    return days


def pair(start, end, ticker, **overrides):
    return dict(
        dict(start=start, end=end, ticker=ticker, start_seen=True, end_status="SEEN", crossing=False,
             factor=1, endpoint=0, left="private-provider", right="private-provider", sessions=21),
        **overrides,
    )


class TrailTests(unittest.TestCase):
    def setUp(self):
        self.days = sample_calendar()
        self.asof = self.days[-1]
        expected = list(zip(self.days[-62:-2], self.days[-61:-1], strict=True))
        self.start, self.end = expected[0]
        self.rows = {start: {} for start, _ in expected}
        self.ticker = "AAPL-199812"
        self.rows[self.start][self.ticker] = pair(self.start, self.end, self.ticker)
        next_start, next_end = expected[1]
        self.rows[next_start]["AAPL"] = pair(next_start, next_end, "AAPL")

    def test_exact_schema_original_row_and_independent_presence(self):
        original = copy.deepcopy(self.rows)
        returned = trail(self.asof, self.days, self.rows, self.ticker)
        self.assertEqual(len(returned), 60)
        self.assertEqual(set(returned[0]), {"start", "end", "ticker", "status", "row"})
        self.assertEqual(returned[0]["status"], "PRESENT")
        self.assertIs(returned[0]["row"], self.rows[self.start][self.ticker])
        self.assertEqual(returned[0]["row"]["factor"], 1)
        self.assertEqual(returned[0]["row"]["endpoint"], 0)
        self.assertEqual(returned[1], dict(
            start=self.end, end=self.days[-60], ticker=self.ticker, status="OUTSIDE", row=None,
        ))
        self.assertEqual(returned[-1]["start"], self.days[-3])
        self.assertEqual(returned[-1]["end"], self.days[-2])
        self.assertEqual(self.rows, original)

    def test_present_without_observed_start_or_end_stays_present(self):
        row = pair(self.start, self.end, CBE, start_seen=False, end_status="OUTSIDE", factor=None, crossing=True)
        self.rows[self.start] = {CBE: row}
        result = trail(self.asof, self.days, self.rows, CBE)[0]
        self.assertEqual(result["status"], "PRESENT")
        self.assertFalse(result["row"]["start_seen"])
        self.assertEqual(result["row"]["end_status"], "OUTSIDE")
        self.assertIsNone(result["row"]["factor"])

    def test_future_or_inexact_signal_rejected(self):
        for asof in (self.days[-2], self.asof[:-2] + "01"):
            with self.subTest(asof=asof), self.assertRaisesRegex(ValueError, "точной датой"):
                trail(asof, self.days, self.rows, self.ticker)

    def test_missing_month_in_window_or_last_end_rejected(self):
        for missing in (self.days[-42], self.days[-2]):
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "последовательных"):
                trail(self.asof, [day for day in self.days if day != missing], self.rows, self.ticker)

    def test_repeat_or_non_iso_date_rejected(self):
        for bad in ([self.days[0], *self.days], [self.days[0].replace("-", ""), *self.days[1:]]):
            with self.assertRaises(ValueError):
                trail(self.asof, bad, self.rows, self.ticker)

    def test_future_start_and_missing_start_rejected(self):
        missing = {start: row for start, row in self.rows.items() if start != self.start}
        for invalid in (self.rows | {self.days[-2]: {}}, missing, missing | {self.days[-2]: {}}):
            with self.assertRaisesRegex(ValueError, "ровно 60"):
                trail(self.asof, self.days, invalid, self.ticker)

    def test_wrong_date_or_label_even_for_unqueried_row_rejected(self):
        for patch_fields in ({"end": self.asof}, {"start": self.end}, {"ticker": "B"}):
            with self.subTest(patch_fields=patch_fields), self.assertRaisesRegex(ValueError, "ключ пары"):
                bad = pair(self.start, self.end, "A") | patch_fields
                trail(self.asof, self.days, self.rows | {self.start: {"A": bad}}, self.ticker)

    def test_bad_observability_is_structural_error(self):
        for patch_fields in ({"start_seen": 1}, {"end_status": "MISSING"}):
            with self.subTest(patch_fields=patch_fields), self.assertRaisesRegex(ValueError, "наблюдаемость"):
                bad = pair(self.start, self.end, "A") | patch_fields
                trail(self.asof, self.days, self.rows | {self.start: {"A": bad}}, self.ticker)

    def test_pure_trail_does_not_read_disk(self):
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из чистой функции")):
            returned = trail(self.asof, self.days, self.rows, self.ticker)
            self.assertEqual(len(returned), 60)

    def test_api_imported_by_file_with_arbitrary_name(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        self.assertEqual(api.trail(self.asof, self.days, self.rows, self.ticker)[0]["status"], "PRESENT")


class ScopeTests(unittest.TestCase):
    def test_published_status_hides_all_individual_numeric_payload(self):
        start, end = "2000-01-31", "2000-02-29"
        record = pair(start, end, "AAPL", factor=123.456, endpoint=0.12, hidden="private")
        exported = public_status(dict(start=start, end=end, ticker="AAPL", status="PRESENT", row=record))
        self.assertEqual(set(exported), {
            "start", "end", "ticker", "status", "start_seen", "end_status", "crossing",
            "new_factor_status", "s03_endpoint_field_status",
        })
        self.assertEqual(exported["new_factor_status"], "KNOWN")
        self.assertNotIn(123.456, exported.values())
        self.assertNotIn("private", exported.values())

    def test_public_status_for_absence_keeps_calendar_and_unknown_flags(self):
        exported = public_status(dict(start="2000-01-31", end="2000-02-29", ticker=CBE, status="OUTSIDE", row=None))
        self.assertEqual(exported["end"], "2000-02-29")
        self.assertEqual(exported["status"], "OUTSIDE")
        self.assertIsNone(exported["start_seen"])
        self.assertIsNone(exported["end_status"])
        self.assertEqual(exported["new_factor_status"], "UNKNOWN")

    def test_duplicate_rows_are_stopped_before_indexing(self):
        start, end = "2000-01-31", "2000-02-29"
        row = pair(start, end, "AAPL")
        with self.assertRaisesRegex(ValueError, "повтор ключа"):
            index_pairs(start, [row, row])

    def test_live_prefix_requests_only_eligible_blocks(self):
        calendar = sample_calendar()
        asof = calendar[-1]
        bounds = window_pairs(asof, calendar)
        by_start = {start: {"AAPL": pair(start, end, "AAPL")} for start, end in bounds}
        expected = trail(asof, calendar, by_start, "AAPL")
        allowed = [(start, end, list(by_start[start].values()), []) for start, end in bounds]

        with (
            patch.object(pairs, "FIRST", asof),
            patch.object(pairs.tape, "dates", return_value=calendar),
            patch.object(pairs, "blocks", return_value=iter(allowed)) as loader,
        ):
            result = check_first_window(Path("TEST"), expected)
            loader.assert_called_once_with(asof, Path("TEST"), only_window=True)
        self.assertTrue(result["same_full_trail"])
        self.assertEqual(result["rejected_t_minus_1_start"], calendar[-2])
        self.assertEqual(result["last_read_end"], calendar[-2])

    def test_actual_first_window_may_start_after_calendar_eligibility(self):
        end = "1995-02-28"
        eligible = "1995-03-31"
        signals = ["1996-12-31", "1997-01-31", "1997-02-28"]
        windows = [dict(asof=day, first_start=TARGET_START, last_start="1995-07-31", last_end="1995-08-31")
                   for day in signals]
        timing = pair_timing(signals, signals[:2], end, [end, eligible, *signals], windows)
        self.assertEqual(timing["first_calendar_eligible"], eligible)
        self.assertEqual(timing["first_tested_signal"], signals[0])
        self.assertEqual(timing["last_tested_signal"], signals[1])
        self.assertEqual(timing["excluded_after_window"], signals[2])
