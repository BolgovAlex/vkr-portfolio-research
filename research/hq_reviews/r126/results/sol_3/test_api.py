"""Авторские проверки фаз, индексного выхода и фондовых кандидатов"""

import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import UNKNOWN, advance


def fund(ticker, cusip, provider=""):
    return dict(ticker=ticker, security_id=cusip, provider_ticker=provider)


def frame(day, tickers=(), events=(), funds=()):
    return dict(day=day, base=[dict(day=day, ticker=ticker) for ticker in tickers],
                events=list(events), funds=list(funds))


def event(day, ticker="ZZ-OLD", state="PENDING", event_id="synthetic/event", **overrides):
    claims = "0" if state == "REPLACED" else UNKNOWN
    original = dict(day=day, ticker=ticker, event_id=event_id, state=state,
                    kind="CONVERSION", successor="ZZ-NEW", cash_claim=claims,
                    whole_claim=claims, fraction_claim=claims, special_claim=claims,
                    free_cash_delta="0", successor_available_delta="0")
    return dict(original, **overrides)


class AdvanceTests(unittest.TestCase):
    def test_api_imports_under_arbitrary_name(self):
        spec = spec_from_file_location("r126_independent", Path(__file__).with_name("api.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        result = module.advance(frame("2001-01-31"), frame("2001-02-28"), {})
        self.assertEqual(result, dict(state={}, phases=[], exits={}))

    def test_accepts_both_phases_in_date_order_without_changing_inputs(self):
        first = event("2001-08-29")
        final = event("2001-08-30", state="REPLACED", fraction_claim="3/7")
        previous = frame("2001-07-31", ["ZZ-OLD"])
        current = frame("2001-08-31", ["ZZ-NEW"], [final, first])
        state = {}
        original = deepcopy((previous, current, state))
        result = advance(previous, current, state)
        self.assertEqual(result["phases"], [first, final])
        self.assertEqual(result["state"], {final["event_id"]: final})
        exit_row = result["exits"]["ZZ-OLD"]
        self.assertEqual((exit_row["status"], exit_row["rights_status"], exit_row["availability_status"]),
                         ("REPLACED", "KNOWN", UNKNOWN))
        self.assertEqual(exit_row["trading_end_status"], UNKNOWN)
        result["phases"][1]["state"] = "EDITED_TEST"
        self.assertEqual((previous, current, state), original)

    def test_left_edge_is_carried_and_not_accepted_twice(self):
        pending = event("2012-11-30")
        october = frame("2012-10-31", ["ZZ-OLD"])
        november = frame("2012-11-30", ["ZZ-OLD"], [pending])
        snapshot = advance(october, november, {})
        self.assertEqual(snapshot["phases"], [pending])
        self.assertFalse(snapshot["exits"])
        december = frame("2012-12-31", [], [pending])
        carried = advance(november, december, snapshot["state"])
        self.assertEqual(carried["phases"], [])
        self.assertEqual(carried["exits"]["ZZ-OLD"]["status"], "PENDING")
        final = event("2012-12-03", state="REPLACED", cash_claim="5/7")
        december["events"].append(final)
        replaced = advance(november, december, snapshot["state"])
        self.assertEqual(replaced["phases"], [final])
        self.assertEqual(replaced["state"][final["event_id"]], final)
        self.assertEqual(snapshot["state"][pending["event_id"]], pending)

    def test_old_event_does_not_prove_new_exit_or_delisting(self):
        old = event("2001-01-17", state="REPLACED")
        left = frame("2001-03-30", ["ZZ-OLD", "ZZ-SIMILAR"])
        right = frame("2001-04-30", ["ZZ-SIMILAR"])
        result = advance(left, right, {old["event_id"]: old})
        self.assertEqual(list(result["exits"]), ["ZZ-OLD"])
        row = result["exits"]["ZZ-OLD"]
        self.assertIsNone(row["event_id"])
        self.assertEqual((row["status"], row["reason"], row["phase_state"]),
                         (UNKNOWN, "OLDER_EVENT_LINK_UNKNOWN", "REPLACED"))

    def test_distinguishes_venue_event_from_terms(self):
        notice = event("2003-07-15", kind="VENUE", state=UNKNOWN)
        for key in ("cash_claim", "whole_claim", "fraction_claim", "special_claim"):
            del notice[key]
        result = advance(frame("2003-06-30", ["ZZ-OLD"]), frame("2003-07-31", events=[notice]), {})
        row = result["exits"]["ZZ-OLD"]
        self.assertEqual((row["phase_kind"], row["reason"], row["rights_status"], row["trading_end_status"]),
                         ("VENUE", "VENUE_ONLY", UNKNOWN, UNKNOWN))
        self.assertEqual(row["event_id"], notice["event_id"])

    def test_fund_retention_and_different_literal_ticker(self):
        left = frame("2021-11-30", ["ZZ-OLD"], funds=[fund("ZZ-OLD", "CUSIP.ZZ0000001")])
        exact = frame("2021-12-31", funds=[fund("ZZ-OLD", "CUSIP.ZZ0000001")])
        renamed = frame("2021-12-31", funds=[fund("ZZ-OTHER", "CUSIP.ZZ0000001", provider="ZZ-OLD")])
        absent = frame("2021-12-31", funds=[fund("ZZ-OLD", "CUSIP.ZZ0000002")])
        for current, expected in (
            (exact, ("SAME_CUSIP_SAME_TICKER", "EXACT")),
            (renamed, ("SAME_CUSIP_OTHER_TICKER", "NO_EXACT_TICKER")),
            (absent, ("ABSENT_FROM_FUND_FRAME", "EXACT")),
        ):
            with self.subTest(expected=expected):
                row = advance(left, current, {})["exits"]["ZZ-OLD"]
                self.assertEqual((row["fund_status"], row["fund_current_match"]), expected)
                self.assertEqual(row["trading_end_status"], UNKNOWN)
        self.assertEqual(advance(left, renamed, {})["exits"]["ZZ-OLD"]["fund_previous_match"], "EXACT")

    def test_conflicting_fund_candidates_remain_unknown(self):
        basis = fund("ZZ-OLD", "CUSIP.ZZ0000001")
        prior = frame("2021-11-30", ["ZZ-OLD"], funds=[basis])
        conflicts = [basis, fund("ZZ-OTHER", "CUSIP.ZZ0000001")]
        current = frame("2021-12-31", funds=conflicts)
        row = advance(prior, current, {})["exits"]["ZZ-OLD"]
        self.assertEqual((row["fund_current_match"], row["fund_status"]), ("AMBIGUOUS_CUSIP", UNKNOWN))

        ambiguous = frame("2021-11-30", ["ZZ-OLD"], funds=[basis, fund("ZZ-OLD", "CUSIP.ZZ0000002")])
        row = advance(ambiguous, frame("2021-12-31", funds=[basis]), {})["exits"]["ZZ-OLD"]
        self.assertEqual((row["fund_previous_match"], row["fund_current_match"], row["fund_status"]),
                         ("AMBIGUOUS_TICKER", "EXACT", UNKNOWN))

    def test_rejects_future_conflicting_and_nonadjacent_input(self):
        a = frame("2012-11-30", ["ZZ-OLD"])
        b = frame("2012-12-31", events=[event("2012-11-30")])
        with self.assertRaisesRegex(ValueError, "LEFT_EDGE_STATE_CONFLICT"):
            advance(a, b, {})
        with self.assertRaisesRegex(ValueError, "OUTSIDE_FRAME"):
            advance(a, frame("2012-12-31", events=[event("2013-01-02")]), {})
        with self.assertRaisesRegex(ValueError, "INVALID_LEFT_STATE"):
            row = event("2012-12-03")
            advance(a, frame("2012-12-31"), {row["event_id"]: row})
        with self.assertRaisesRegex(ValueError, "EXPECTED_ADJACENT_MONTHS"):
            advance(a, frame("2013-01-31"), {})
        with self.assertRaisesRegex(ValueError, "DUPLICATE_PHASE"):
            row = event("2012-12-03")
            advance(a, frame("2012-12-31", events=[row, row]), {})

    def test_does_not_choose_between_same_day_events(self):
        first = event("2012-12-03", state="REPLACED")
        second = event("2012-12-03", event_id="synthetic/other", kind="VENUE", state=UNKNOWN)
        result = advance(frame("2012-11-30", ["ZZ-OLD"]),
                         frame("2012-12-31", events=[first, second]), {})
        self.assertEqual(len(result["phases"]), 2)
        row = result["exits"]["ZZ-OLD"]
        self.assertEqual((row["event_id"], row["status"], row["reason"]),
                         (None, UNKNOWN, "AMBIGUOUS_LATEST_EVENTS"))
