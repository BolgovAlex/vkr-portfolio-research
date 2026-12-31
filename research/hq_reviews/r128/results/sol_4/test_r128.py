"""Авторские пробы точных связей, границ месяца и условного времени"""

import unittest
from copy import deepcopy
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from api import proxy
from r128 import feed
from run import GUARDED, SENSITIVITY, Month, _metrics, _record, decision_rows

START, END = "2020-01-31", "2020-02-28"


def fund(ticker="A", cusip="C1", provider="SERIES1"):
    return {"ticker": ticker, "security_id": cusip, "provider_ticker": provider}


def panel(cusip="C1", provider="SERIES1", **changes):
    return {
        "signal_date": START, "label_end_date": END, "security_id": cusip,
        "provider_ticker": provider, "status": "observed_archive_proxy",
        "provider_adjusted_return_proxy": 0.125,
        "available_at_utc": f"{END}T21:00:00Z", "quarantine": [],
        **changes,
    }


def frames():
    left = {
        "day": START, "base": [{"day": START, "ticker": "A", "observed": False}],
        "extra": [], "funds": [fund()], "events": [],
    }
    right = {
        "day": END, "start": START, "span": [START, "2020-02-03", END],
        "base": [], "events": [], "funds": [], "panel": [panel()],
    }
    return left, right


class ProxyTest(unittest.TestCase):
    def test_exit_with_start_link_and_no_right_record(self):
        left, right = frames()
        del right["funds"]
        saved = deepcopy((left, right))
        result = proxy(left, right)
        self.assertEqual(list(result), ["A"])
        self.assertEqual(result["A"]["value"], 0.125)
        self.assertEqual(result["A"]["label_end_date"], END)
        self.assertEqual((left, right), saved)

    def test_literal_ticker_and_both_observed_statuses(self):
        left, right = frames()
        right["panel"] = [
            panel(status="observed_saved_snapshot_proxy", provider_adjusted_return_proxy=0),
        ]
        self.assertEqual(proxy(left, right)["A"]["value"], 0)
        left["funds"][0]["ticker"] = "a"
        self.assertEqual(proxy(left, right)["A"]["reason"], "NO_START_CUSIP")

    def test_cusip_and_permno_do_not_substitute(self):
        left, right = frames()
        left["extra"].append({"day": START, "ticker": "A", "id": "P1"})
        left["funds"].clear()
        result = proxy(left, right)["A"]
        self.assertEqual(result["reason"], "NO_START_CUSIP")
        self.assertIsNone(result["value"])

    def test_reverse_start_cusip_and_provider_uniqueness(self):
        left, right = frames()
        for other, reason in (
            (fund("B", "C1", "SERIES2"), "START_CUSIP_AMBIGUOUS"),
            (fund("B", "C2", "SERIES1"), "START_PROVIDER_SHARED"),
        ):
            with self.subTest(reason=reason):
                left["funds"] = [fund(), other]  # B не входит в исходный индекс
                self.assertEqual(proxy(left, right)["A"]["reason"], reason)
                left["base"].append({"day": START, "ticker": "B"})
                result = proxy(left, right)
                self.assertEqual({row["reason"] for row in result.values()}, {reason})
                left["base"].pop()

    def test_reverse_panel_uniqueness_preserves_other_links(self):
        left, right = frames()
        left["base"].append({"day": START, "ticker": "B"})
        left["funds"].append(fund("B", "C2", "SERIES2"))
        for conflicting in (panel("C1", "SERIES3"), panel("C3", "SERIES1")):
            with self.subTest(conflicting=conflicting["security_id"]):
                right["panel"] = [panel(), panel("C2", "SERIES2"), conflicting]
                result = proxy(left, right)
                self.assertEqual(result["A"]["reason"], "PANEL_LINK_AMBIGUOUS")
                self.assertEqual(result["B"]["value"], 0.125)

    def test_exact_provider_and_cusip_required(self):
        left, right = frames()
        for rows, reason in (
            ([panel("C2")], "PANEL_CUSIP_MISMATCH"),
            ([panel(provider="series1")], "PANEL_PROVIDER_MISMATCH"),
            ([], "NO_PANEL_RECORD"),
        ):
            with self.subTest(reason=reason):
                right["panel"] = rows
                self.assertEqual(proxy(left, right)["A"]["reason"], reason)
        left["funds"] = [fund(provider=None)]
        self.assertEqual(proxy(left, right)["A"]["reason"], "NO_START_PROVIDER")

    def test_right_evidence_only_vetoes_a_dated_contradiction(self):
        left, right = frames()
        right["funds"] = [fund("RENAMED", "C1", "SERIES3")]
        right["events"] = [{"day": END, "ticker": "A", "kind": "VENUE"}]
        self.assertEqual(proxy(left, right)["A"]["value"], 0.125)
        for contradicting in (fund("A", "C5", "SERIES5"), fund("X", "C5", "SERIES1")):
            right["funds"].append(contradicting)
            self.assertEqual(proxy(left, right)["A"]["reason"], "END_IDENTITY_CONFLICT")
            right["funds"].pop()
        right["events"][0]["kind"] = "CONVERSION"
        self.assertEqual(proxy(left, right)["A"]["reason"], "END_IDENTITY_CONFLICT")
        right["events"].clear()
        left["events"] = [{"day": "2020-01-30", "ticker": "A", "kind": "CONVERSION"}]
        self.assertEqual(proxy(left, right)["A"]["value"], 0.125)
        left["events"][0]["day"] = START
        self.assertEqual(proxy(left, right)["A"]["reason"], "END_IDENTITY_CONFLICT")

    def test_end_pair_duplicates_and_other_scope(self):
        left, right = frames()
        right["span"].pop()
        with self.assertRaisesRegex(ValueError, "current.span"):
            proxy(left, right)
        left, right = frames()
        right["panel"][0]["label_end_date"] = "2020-02-27"
        with self.assertRaisesRegex(ValueError, "panel"):
            proxy(left, right)
        right["panel"] = [panel(), panel()]
        with self.assertRaisesRegex(ValueError, "повтор"):
            proxy(left, right)
        right["panel"] = [panel()]
        left["funds"] = [fund(), fund()]
        with self.assertRaisesRegex(ValueError, "повтор"):
            proxy(left, right)
        right["day"] = "2022-01-31"
        with self.assertRaisesRegex(ValueError, "current.day"):
            proxy(left, right)

    def test_scope_and_missing_observation_clock(self):
        left, right = frames()
        for timestamp, reason in (
            (None, "NO_OBSERVATION_CLOCK"),
            ("2020-02-27T23:59:59Z", "OBSERVATION_CLOCK_OUTSIDE"),
            ("2021-12-31T23:30:00-03:00", "OBSERVATION_CLOCK_OUTSIDE"),
        ):
            with self.subTest(reason=reason):
                right["panel"] = [panel(available_at_utc=timestamp)]
                self.assertEqual(proxy(left, right)["A"]["reason"], reason)
        right["panel"] = [panel(available_at_utc=f"{END}T21:00:00")]
        with self.assertRaisesRegex(ValueError, "часовой пояс"):
            proxy(left, right)

    def test_invalid_proxy_and_status_are_unknown(self):
        left, right = frames()
        for value in (None, "0.125", float("inf"), float("nan"), -1, -2, True, 10**400):
            with self.subTest(value_type=type(value)):
                right["panel"] = [panel(provider_adjusted_return_proxy=value)]
                result = proxy(left, right)["A"]
                self.assertIsNone(result["value"])
                self.assertEqual(result["reason"], "INVALID_PROXY")
        right["panel"] = [panel(status="unknown")]
        self.assertEqual(proxy(left, right)["A"]["reason"], "UNOBSERVED_STATUS")

    def test_only_quarantine_changes_under_sensitivity(self):
        left, right = frames()
        for flags in (["admission"], ["label"], ["label", "admission"]):
            right["panel"] = [panel(quarantine=flags)]
            blocked = proxy(left, right)["A"]
            bypass = proxy(left, right, quarantine=False)["A"]
            self.assertEqual(blocked["reason"], "QUARANTINED")
            self.assertIsNone(blocked["value"])
            self.assertEqual(bypass["value"], 0.125)
            self.assertEqual(blocked["available_at_utc"], bypass["available_at_utc"])
            self.assertEqual(blocked["quarantine_flags"], tuple(sorted(flags)))
        right["panel"][0]["available_at_utc"] = None
        self.assertEqual(proxy(left, right), proxy(left, right, quarantine=False))

    def test_cutoff_data_can_be_retrospectively_observed(self):
        left, right = frames()
        day = "2020-03-31"
        cutoff = f"{day}T20:00:00Z"
        right["panel"] = [panel(available_at_utc=cutoff)]
        result = proxy(left, right)["A"]
        self.assertTrue(feed.usable_at(result, day, cutoff))
        self.assertFalse(feed.usable_at(result, END, f"{END}T23:59:59Z"))
        right["panel"][0]["available_at_utc"] = f"{day}T20:00:00.000001Z"
        late = proxy(left, right)["A"]
        self.assertEqual(late["value"], 0.125)
        self.assertFalse(feed.usable_at(late, day, cutoff))


class WindowTest(unittest.TestCase):
    def test_delayed_candidate_and_missing_clock_on_sixty_pairs(self):
        days = [
            f"{2016 + (9 + index) // 12}-{(9 + index) % 12 + 1:02d}-01"
            for index in range(62)
        ]
        pairs = list(zip(days[:60], days[1:61], strict=True))
        months = [Month(start, end) for start, end in pairs]
        day = days[-1]
        cutoff = f"{day}T20:00:00Z"
        altered = deepcopy(months)
        for batch, stamp in ((months, cutoff), (altered, f"{day}T20:00:00.000001Z")):
            last = batch[-1]
            last.baseline.update(members=1, missing=1, exits=1)
            for mode in (GUARDED, SENSITIVITY):
                _record(last, mode, {
                    "value": 0.125, "available_at_utc": stamp,
                    "reason": "observed_archive_proxy",
                }, {}, True)

        frame = {"day": day, "decision_at": cutoff}
        at, _ = decision_rows(frame, months, pairs)
        after, gaps = decision_rows(frame, altered, pairs)
        self.assertEqual(at[0]["exit_gain"], 1)
        self.assertEqual((after[0]["gain"], after[0]["late_candidates"]), (0, 1))
        self.assertEqual(gaps[GUARDED]["AFTER_CUTOFF"], 1)
        frame["decision_at"] = None
        no_clock, gaps = decision_rows(frame, months, pairs)
        self.assertEqual((no_clock[0]["gain"], no_clock[0]["no_clock_candidates"]), (0, 1))
        self.assertEqual(gaps[GUARDED]["NO_DECISION_CLOCK"], 1)
        with self.assertRaisesRegex(ValueError, "60"):
            decision_rows(frame, months[:-1], pairs)

    def test_novel_overlap_is_not_gain(self):
        overlap = _metrics(0.1, [0.1, -0.001])
        self.assertEqual(overlap["exact_duplicate"], 1)
        self.assertEqual(overlap["any_difference"], 1)
        self.assertEqual(overlap["opposite_sign"], 1)
        self.assertEqual(overlap["gain"], 0)
        self.assertEqual(_metrics(0, [0.1])["zero_disagreement"], 1)
        self.assertEqual(_metrics(0, [])["gain"], 1)


if __name__ == "__main__":
    unittest.main()
