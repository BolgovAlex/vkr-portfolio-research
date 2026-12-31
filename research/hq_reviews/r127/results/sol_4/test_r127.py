import sys
import unittest
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from api import changes
from r127 import feed
from run import _edge_echo, _month

START = "2020-01-31"
END = "2020-02-28"
KEY = "ZZ.001"
ALTERNATE = "ZZ.002"
SPAN = [START, *[
    day.isoformat() for i in range(1, 29)
    if (day := date(2020, 2, i)).weekday() < 5 and i != 17
]]


def fund(ticker=KEY, security="CUSIP:A", provider="ZZ1"):
    return {"ticker": ticker, "security_id": security, "provider_ticker": provider}


def window(ticker=KEY, security="CUSIP:A", provider="ZZ1", last=125):
    bars = [[100, "source-a", True] for _ in SPAN]
    bars[-1][0] = last
    return {**fund(ticker, security, provider), "bars": bars}


def frame(day, ticker=KEY, observed=True, security: str | None = "CUSIP:A", provider="ZZ1"):
    return {
        "day": day, "start": START if day == END else None, "span": SPAN.copy() if day == END else [],
        "base": [{"day": day, "ticker": ticker, "observed": observed}], "events": [], "extra": [],
        "funds": [fund(ticker, security, provider)] if security is not None else [], "adjusted": [], "history": [],
    }


def refused(reason):
    return {"value": None, "reason": reason, "blockers": [reason]}


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.previous = frame(START)
        self.current = frame(END)
        self.current["adjusted"] = [window()]

    def test_exact_ratio_zero_and_no_use_of_history_or_old_window(self):
        self.previous["adjusted"] = [window(last=250)]
        self.current["history"] = [{"future": "2021-12-31", "unused": 15}]
        before = deepcopy((self.previous, self.current))
        self.assertEqual(changes(self.previous, self.current)[KEY], {"value": 0.25, "reason": "OK", "blockers": []})
        self.assertEqual((self.previous, self.current), before)
        self.current["adjusted"] = [window(last=100)]
        self.assertEqual(changes(self.previous, self.current)[KEY]["value"], 0.0)

    def test_only_exact_ticker_both_observed_endpoints_and_old_membership(self):
        for previous, current, expected in (
            (frame(START, observed=False), self.current, "START_NO_CLOSE"),
            (self.previous, self.current | {"base": frame(END, observed=False)["base"]}, "END_NO_CLOSE"),
            (self.previous, frame(END, ticker=ALTERNATE), "END_OUTSIDE"),
        ):
            with self.subTest(expected=expected):
                result = changes(previous, current)
                self.assertEqual(result, {KEY: refused(expected)})
        self.assertEqual(changes(self.previous, frame(END))[KEY], refused("NO_ADJUSTED_WINDOW"))

    def test_both_month_edges_and_inside_events_block(self):
        for day in (START, "2020-02-13", END):
            with self.subTest(day=day):
                previous, current = deepcopy((self.previous, self.current))
                (previous if day == START else current)["events"] = [{"day": day, "ticker": KEY}]
                self.assertEqual(changes(previous, current)[KEY], refused("EVENT_CROSSING"))
        self.previous["events"] = [{"day": "2020-01-30", "ticker": KEY}]
        self.assertEqual(changes(self.previous, self.current)[KEY]["reason"], "OK")

    def test_right_edge_alone_missing_or_changed_cusip_and_provider_label(self):
        for previous, current, reason in (
            (frame(START, security=None), self.current, "NO_START_CUSIP"),
            (self.previous, frame(END, security=None), "CUSIP_DISAPPEARED"),
            (self.previous, frame(END, security="CUSIP:B"), "CUSIP_CHANGED"),
            (self.previous, frame(END, provider="RENAMED"), "PROVIDER_TICKER_CHANGED"),
        ):
            with self.subTest(reason=reason):
                self.assertEqual(changes(previous, current)[KEY], refused(reason))

    def test_reverse_ambiguity_and_non_index_provider_owner(self):
        for side in ("START", "END"):
            with self.subTest(side=side):
                previous, current = deepcopy((self.previous, self.current))
                frame_to_change = previous if side == "START" else current
                frame_to_change["funds"].append(fund(ALTERNATE, "CUSIP:A", "ZZ2"))
                self.assertEqual(changes(previous, current)[KEY], refused(f"SHARED_CUSIP_{side}"))
                frame_to_change["funds"][-1] = fund(ALTERNATE, "CUSIP:B", "ZZ1")
                self.assertEqual(changes(previous, current)[KEY], refused("SHARED_PROVIDER_TICKER"))

    def test_shared_permno_does_not_replace_the_cusip_decision(self):
        self.current["base"].extend(frame(END, ticker=ALTERNATE)["base"])
        self.current["extra"] = [{"day": END, "ticker": ticker, "id": "P-SYN"} for ticker in (KEY, ALTERNATE)]
        result = changes(self.previous, self.current)
        self.assertEqual(result, {KEY: {"value": 0.25, "reason": "OK", "blockers": []}})

    def test_missing_right_and_interior_prices_and_one_source_every_day(self):
        for index, bar, reason in (
            (0, None, "NO_LEFT_PRICE"), (-1, None, "NO_RIGHT_PRICE"),
            (2, None, "MISSING_INTERIOR_PRICE"), (2, [100, "source-b", True], "SOURCE_CHANGED"),
            (2, [float("inf"), "source-a", True], "INVALID_ADJUSTED_PRICE"),
        ):
            with self.subTest(reason=reason):
                candidate = window()
                candidate["bars"][index] = bar
                self.current["adjusted"] = [candidate]
                self.assertEqual(changes(self.previous, self.current)[KEY], refused(reason))

    def test_late_conditional_bar_and_unproven_strict_availability(self):
        cutoff = datetime(2020, 2, 28, 16, tzinfo=timezone.utc)
        early = cutoff - timedelta(minutes=1)
        late = cutoff + timedelta(minutes=1)
        self.assertTrue(feed.available(cutoff, early, cutoff))
        self.assertFalse(feed.available(cutoff, late, early))
        self.assertFalse(feed.available(cutoff, early, late))
        self.assertFalse(feed.available(cutoff, early, None))
        bars = self.current["adjusted"][0]["bars"]
        bars[-1][2] = feed.available(cutoff, early, late)
        actual = changes(self.previous, self.current)[KEY]
        self.assertEqual(actual, refused("OUTSIDE_CONDITIONAL_TIME"))
        bars[-1][2] = None
        self.assertEqual(changes(self.previous, self.current)[KEY], refused("UNKNOWN_CONDITIONAL_TIME"))

    def test_structural_conflicts_and_future_rows_raise(self):
        cases = (
            (self.current | {"span": SPAN[:-1]}, "неверная граница"),
            (self.current | {"span": [*SPAN, "2020-03-02"]}, "неверная граница"),
            (self.current | {"adjusted": [window() | {"bars": window()["bars"][:-1]}]}, "число позиций"),
            (self.current | {"adjusted": [window(), window()]}, "повтор или чужой ключ"),
            (self.current | {"adjusted": [window(security="CUSIP:B")]}, "повтор или чужой ключ"),
            (self.current | {"funds": [fund(), fund()]}, "funds: повтор ключа"),
            (self.current | {"events": [{"day": "2020-03-02", "ticker": KEY}]}, "событие позже кадра"),
        )
        for current, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                changes(self.previous, current)

    def test_observed_archive_difference_on_repeated_edge_is_diagnostic(self):
        self.previous["adjusted"] = [window(last=101)]
        out = changes(self.previous, self.current)
        self.assertEqual(out[KEY]["value"], 0.25)
        self.assertEqual(_edge_echo(self.previous, self.current, out), Counter(different_value=1))
        self.previous["adjusted"][0]["bars"][-1][1] = "source-b"
        self.assertEqual(_edge_echo(self.previous, self.current, out), Counter(different_source=1))


class ReportTests(unittest.TestCase):
    def test_comparison_counts_overlap_new_keys_and_month_length(self):
        previous, current = frame(START), frame(END)
        current["adjusted"] = [window()]
        estimates = {source: {"value": None, "reason": "UNKNOWN"} for source in feed.NAMES}
        estimates["snapshot"] = {"value": 0.25, "reason": "OK"}
        estimates["s03"] = {"value": -0.2, "reason": "OK"}
        current["history"] = [{"ticker": KEY, "start": START, "end": END, "estimates": estimates}]
        signs = defaultdict(Counter)
        _, month, _ = _month(previous, current, signs, defaultdict(lambda: defaultdict(list)), {})
        self.assertEqual((month["s02_known"], month["unique_gain"], month["s02_lost_at_21"]), (1, 0, 1))
        self.assertEqual(signs["ALL", "snapshot"]["exact_equal"], 1)
        self.assertEqual(signs["ALL", "s03"]["opposite_sign"], 1)
        estimates["snapshot"] = estimates["s03"] = {"value": None, "reason": "UNKNOWN"}
        _, month, _ = _month(previous, current, defaultdict(Counter), defaultdict(lambda: defaultdict(list)), {})
        self.assertEqual((month["prior_gaps"], month["unique_gain"], month["gain_lost_at_21"], month["remaining_gaps"]), (1, 1, 1, 0))


if __name__ == "__main__":
    unittest.main()
