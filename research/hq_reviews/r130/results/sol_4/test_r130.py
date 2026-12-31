"""Авторские пробы календаря, двух сценариев и слепой медианы"""

import sys
import unittest
from collections import Counter
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r129.feed import VERSIONS
from r130 import feed
from r130.results.sol_4 import run
from r130.results.sol_4.api import score
from r130.results.sol_4.diagnostics import (
    blind_errors, donor_sample, fill_sensitivity, hidden, observations, sources,
)
from r130.results.sol_4.report import MASKED, _median

F = Fraction
START, END = "2021-11-30", "2021-12-31"


def response(*, leaving=False, **values):
    return {"leaving": leaving, "values": dict.fromkeys(VERSIONS) | values}


def frame(rows, *, start=START, end=END):
    members = {
        ticker: {"permno": ticker, "cusip": None, "values": dict.fromkeys(feed.FIELDS, 1)}
        for ticker in rows
    }
    return {"day": start, "members": members}, {"start": start, "day": end, "rows": rows}


class ScoreTest(unittest.TestCase):
    def test_calendar_selects_full_series_not_preferred_row(self):
        rows = {"A": response(snapshot="0.03"), "B": response(s02="0.07")}
        cases = (
            ("2021-09-30", "2021-10-29", "snapshot", "3/1000"),
            ("2021-10-29", "2021-11-30", "s02", "7/1000"),
            (START, END, "s02", "7/1000"),
        )
        for start, end, series, contribution in cases:
            with self.subTest(end=end):
                signal, outcome = frame(rows, start=start, end=end)
                result = score(signal, dict.fromkeys(rows, F(1, 10)), outcome)
                self.assertEqual(result["series"], series)
                self.assertEqual(result["known"], F(1, 10))
                self.assertEqual(result["unknown"], F(1, 10))
                self.assertEqual(result["flat"], F(contribution))
                self.assertIsNone(result["exact"])

    def test_zero_and_exit_loss_use_full_capital(self):
        signal, outcome = frame({
            "A": response(s02=0), "B": response(leaving=True),
            "C": response(), "D": response(s02="0.5", leaving=True),
        })
        w = {"A": F(1, 10), "B": F(1, 5), "C": F(1, 5), "D": F(1, 10)}
        before = deepcopy((signal, w, outcome))
        self.assertEqual(score(signal, w, outcome), {
            "series": "s02", "known": F(1, 5), "unknown": F(2, 5), "exit_unknown": F(1, 5),
            "exact": None, "flat": F(1, 20), "exit_loss": -F(3, 20),
        })
        self.assertEqual((signal, w, outcome), before)

    def test_absence_entire_series_stays_unknown_and_cash_is_zero(self):
        signal, outcome = frame({"A": response(snapshot="0.05", leaving=True)})
        missing = score(signal, {"A": F(1, 10)}, outcome)
        self.assertEqual(missing, {
            "series": "s02", "known": F(0), "unknown": F(1, 10), "exit_unknown": F(1, 10),
            "exact": None, "flat": None, "exit_loss": None,
        })
        empty = score(signal, {"A": F(0)}, outcome)
        self.assertEqual((empty["exact"], empty["flat"], empty["exit_loss"]), (0, 0, 0))

    def test_rejects_wrong_days_even_within_the_right_month(self):
        signal, outcome = frame({"A": response(s02=0)})
        w = {"A": F(1, 10)}
        self.assertEqual(score(signal, w, outcome)["exact"], F(0))
        for end in ("2021-12-01", "2022-01-31"):
            with self.subTest(end=end):
                with self.assertRaises(ValueError):
                    score(signal, w, outcome | {"day": end})
        for start in ("2021-11-29", "2021-10-29"):
            with self.subTest(start=start):
                with self.assertRaises(ValueError):
                    score(signal | {"day": start}, w, outcome | {"start": start})
        with self.assertRaises(ValueError):
            score(signal, {}, outcome)


def _members(masked, retained):
    pool = [f"TEST{index}" for index in range(100)]
    seen = [key for key in pool if not hidden(START, key)]
    concealed = [key for key in pool if hidden(START, key)]
    return concealed[:masked], seen[:retained]


class DiagnosticsTest(unittest.TestCase):
    def test_mask_is_excluded_before_median_and_exit_never_a_donor(self):
        masked, kept = _members(2, 11)
        leaving = kept[-1]
        rows = {key: response(s02=F(i, 100)) for i, key in enumerate(kept[:-1])}
        rows.update({key: response(s02=F(5)) for key in masked})
        rows[leaving] = response(leaving=True, s02=F(9))
        _, outcome = frame(rows)
        labels = observations(outcome)
        sample = donor_sample(START, tuple(rows), labels, {k: v["leaving"] for k, v in rows.items()}, "s02")
        self.assertEqual(set(sample["masked"]), set(masked))
        self.assertEqual(sample["retained_count"], 10)
        self.assertEqual(sample["known_count"], 12)
        self.assertEqual(sample["blind"], F(9, 200))
        self.assertEqual(sample["full"], F(11, 200))
        errors = blind_errors(masked[:1], dict.fromkeys(masked, F(1, 10)), sample)
        self.assertEqual(errors["hidden"], errors["compared"])
        self.assertEqual(errors["median_signed"], F(9, 200) - 5)
        self.assertEqual(errors["zero_abs"], 5)

    def test_minimum_uses_nine_donors_instead_of_counting_hidden_row(self):
        masked, kept = _members(1, 9)
        rows = {key: response(snapshot=0) for key in kept + masked}
        _, outcome = frame(rows)
        exits = dict.fromkeys(rows, False)
        sample = donor_sample(START, tuple(rows), observations(outcome), exits, "snapshot")
        self.assertEqual(sample["known_count"], 10)
        self.assertEqual(sample["full"], F(0))
        self.assertIsNone(sample["blind"])
        result = blind_errors(masked, {masked[0]: F(1, 10)}, sample)
        self.assertEqual((result["hidden"], result["compared"], result["zero_abs"]), (1, 0, 0))

    def test_fills_preserve_exit_and_no_series_status(self):
        rows = {"A": response(s02="0.1"), "B": response(), "X": response(leaving=True)}
        signal, outcome = frame(rows)
        weights = {"A": F(1, 5), "B": F(1, 5), "X": F(2, 5)}
        result = score(signal, weights, outcome)
        labels = observations(outcome)
        exits = {key: row["leaving"] for key, row in rows.items()}
        fills = fill_sensitivity(tuple(rows), weights, labels, exits, result, {"full": F(1, 10)})
        self.assertEqual((fills["filled"], fills["delta"], fills["filled_weight"]), (1, F(1, 50), F(1, 5)))
        self.assertEqual(result["exit_unknown"], F(2, 5))
        unknown = score(signal, {"A": F(0), "B": F(1, 5), "X": F(2, 5)}, outcome)
        part = fill_sensitivity(("B", "X"), weights, labels, exits, unknown, {"full": F(1, 10)})
        self.assertEqual((part["with_donors"], part["filled"], part["delta"]), (1, 0, 0))
        self.assertIsNone(unknown["flat"])

    def test_priority_availability_does_not_confirm_comparable_basis(self):
        rows = {
            "A": response(s02="0.13", s03="0.15", leaving=True),
            "B": response(s03="0.02"),
            "C": response(snapshot="0.1", s02="-0.2", s03="0.1"),
        }
        _, outcome = frame(rows)
        counts, diffs = sources(
            tuple(rows), dict.fromkeys(rows, F(1, 10)), observations(outcome),
            {key: value["leaving"] for key, value in rows.items()}, "snapshot",
        )
        self.assertEqual((counts["s02"], counts["s03"], counts["verified"]), (1, 1, 0))
        self.assertEqual(counts["candidate_weight"], F(1, 5))
        self.assertEqual(counts["exit_candidate_weight"], F(1, 10))
        self.assertEqual(diffs["snapshot", "s02"]["opposite"], 1)
        self.assertEqual(diffs["snapshot", "s03"]["equal"], 1)

    def test_broad_report_hides_effect_if_only_one_month_changes(self):
        contents = Counter(months=300, changed_months=1, abs_delta=F(1, 100))
        self.assertEqual(_median({"V16": contents})[0]["mean_absolute_real_gap_shift_usd"], MASKED)


class RunTest(unittest.TestCase):
    def test_right_edge_is_requested_after_both_start_selections(self):
        signal, outcome = frame({"A": response(s02=0)})
        selections = []
        choose = feed.select

        def select(frame, mode):
            selections.append(mode)
            return choose(frame, mode)

        def right(root, *, first, through):
            self.assertEqual((first, through), (END, END))
            self.assertEqual(selections, ["CORE", "V16"])
            return iter((outcome,))

        with (
            patch.object(feed, "signals", return_value=iter((signal,))),
            patch.object(feed, "outcomes", side_effect=right),
            patch.object(feed, "select", side_effect=select),
        ):
            study = run.analyze(Path(), days=(START,))
        self.assertEqual(study.months[0]["status"], "EXACT")
        self.assertEqual(study.months[1]["status"], "UNKNOWN")

    def test_missing_right_block_keeps_later_independent_pair(self):
        first, middle = "2021-10-29", START
        left, _ = frame({"A": response()}, start=first, end=middle)
        later, outcome = frame({"A": response(s02=0)})

        def signals(root, *, first, through):
            return iter((left if first == "2021-10-29" else later,))

        def outcomes(root, *, first, through):
            if first == middle:
                raise KeyError(first)
            return iter((outcome,))

        with (
            patch.object(feed, "signals", side_effect=signals),
            patch.object(feed, "outcomes", side_effect=outcomes),
        ):
            study = run.analyze(Path(), days=(first, middle))
        self.assertEqual(study.months[0]["input_status"], "MISSING_OUTCOME")
        self.assertIsNone(study.months[0]["exit_unknown_weight"])
        self.assertEqual(study.months[6]["status"], "EXACT")


if __name__ == "__main__":
    unittest.main()
