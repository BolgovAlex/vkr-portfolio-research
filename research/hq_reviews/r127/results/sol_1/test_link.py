import unittest
from copy import deepcopy
from datetime import UTC, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from api import CONDITIONAL_QUOTE, audit_pair, link
from r127 import feed
from run import _gaps, _month, query


ANCHOR = "2020-01-31"
SESSION = "2020-02-03"
LATER = "2020-02-04"
END = "2020-02-28"
A = "CUSIP.TESTAA"
B = "CUSIP.TESTBB"


def membership(day, tickers):
    return [{"day": day, "ticker": ticker, "observed": False, "values": {}} for ticker in tickers]


def fund(ticker, identifier):
    return {"ticker": ticker, "security_id": identifier, "provider_ticker": ticker, "count": 0}


def assignment(identifier=A, **changes):
    return {
        "anchor": ANCHOR,
        "security_id": identifier,
        "date": SESSION,
        "kind": "entry",
        "price": 37.5,
        "quote": CONDITIONAL_QUOTE,
        "event": "no_recorded_event",
        **changes,
    }


def frames(nominal=()):
    previous = {"day": ANCHOR, "base": membership(ANCHOR, ("AA", "BB")), "extra": [], "funds": [fund("AA", A)]}
    current = {
        "day": END, "start": ANCHOR, "span": [ANCHOR, SESSION, LATER, END],
        "base": membership(END, ("AA",)), "extra": [], "funds": [fund("AA", A)], "nominal": list(nominal),
    }
    return previous, current


class LinkTest(unittest.TestCase):
    def test_exact_anchor_issue_session_and_kind(self):
        previous, current = frames([
            assignment(price=37.5), assignment(anchor="2019-12-31", price=10),
            assignment(date=LATER, price=11), assignment(kind="path", price=12),
        ])
        originals = deepcopy((previous, current))
        result = link(previous, current)
        self.assertEqual(list(result), ["AA", "BB"])
        self.assertEqual(result["AA"], {
            "security_id": A, "scheduled": True, "price": 37.5,
            "event": "no_recorded_event", "reason": "CONDITIONAL",
        })
        self.assertEqual(result["BB"], {
            "security_id": None, "scheduled": False, "price": None,
            "event": None, "reason": "CUSIP:NO_SOURCE",
        })
        self.assertEqual((previous, current), originals)

    def test_right_edge_membership_and_late_record_do_not_change_link(self):
        previous, current = frames([assignment()])
        expected = link(previous, current)
        current["base"] = []
        current["funds"] = [fund("RENAMED", A)]
        current["nominal"].extend([assignment(date=LATER, price=123), assignment(kind="path", price=50)])
        self.assertEqual(link(previous, current), expected)

    def test_no_assignment_on_first_session_even_if_path_or_later_assignment_present(self):
        previous, current = frames([assignment(kind="path"), assignment(date=LATER)])
        self.assertEqual(link(previous, current)["AA"], {
            "security_id": A, "scheduled": False, "price": None, "event": None, "reason": "NO_ASSIGNMENT",
        })

    def test_ambiguity_on_start_and_end_link_cannot_choose_key(self):
        previous, current = frames([assignment()])
        previous["funds"].append(fund("AA", B))
        linked, unmatched = audit_pair(previous, current)
        self.assertEqual(linked["AA"]["reason"], "CUSIP:AMBIGUOUS")
        self.assertIsNone(linked["AA"]["security_id"])
        self.assertEqual(unmatched[(ANCHOR, A, SESSION)]["reason"], "UNPROVEN_LINK")

    def test_positive_price_requires_quote_and_finite_number(self):
        cases = (
            ({"quote": "unresolved_price_basis"}, "UNRESOLVED_BASIS"),
            ({"quote": None}, "QUOTE_UNKNOWN"),
            ({"price": 0}, "PRICE_UNKNOWN"),
            ({"price": -1}, "PRICE_UNKNOWN"),
            ({"price": float("inf")}, "PRICE_UNKNOWN"),
            ({"price": float("nan")}, "PRICE_UNKNOWN"),
            ({"price": True}, "PRICE_UNKNOWN"),
            ({"price": None}, "PRICE_UNKNOWN"),
        )
        for changes, reason in cases:
            with self.subTest(reason=reason, changes=changes):
                previous, current = frames([assignment(event="unresolved_cash_amount_or_payment", **changes)])
                row = link(previous, current)["AA"]
                self.assertTrue(row["scheduled"])
                self.assertIsNone(row["price"])
                self.assertEqual(row["reason"], reason)
                self.assertEqual(row["event"], "unresolved_cash_amount_or_payment")

    def test_known_nominal_and_unknown_event_remain_distinct(self):
        previous, current = frames([assignment(event=None)])
        linked, unmatched = audit_pair(previous, current)
        counts = _month(linked, unmatched)
        self.assertEqual(counts["priced"], 1)
        self.assertEqual(counts["priced_with_event_state"], 0)

    def test_duplicate_matching_entry_raises(self):
        previous, current = frames([assignment(), assignment()])
        with self.assertRaisesRegex(ValueError, "повтор строки назначения"):
            link(previous, current)

    def test_wrong_boundary_or_calendar_raises(self):
        for changes in (
            {"span": [ANCHOR, SESSION, LATER]},
            {"span": [ANCHOR, END, LATER, END]},
            {"span": [ANCHOR]},
            {"start": "2019-12-31"},
        ):
            with self.subTest(changes=changes):
                previous, current = frames()
                with self.assertRaisesRegex(ValueError, "span|границы|соседними"):
                    link(previous, {**current, **changes})

    def test_arbitrary_module_name(self):
        spec = spec_from_file_location("r127_integration", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        previous, current = frames([assignment()])
        self.assertEqual(api.link(previous, current), link(previous, current))


class AuditTest(unittest.TestCase):
    def test_unmatched_evidence_is_separate_from_start_link(self):
        outside = "CUSIP.OUT"
        renamed = "CUSIP.REN"
        end_missing = "CUSIP.MISSING"
        unproven = "CUSIP.UNP"
        previous, current = frames([
            assignment(), assignment(outside), assignment(renamed), assignment(end_missing),
            assignment(unproven), assignment(A, date=LATER),
        ])
        previous["funds"].extend([fund("OO", outside), fund("OLD", renamed), fund("GONE", end_missing)])
        current["funds"].extend([fund("OO", outside), fund("NEW", renamed), fund("RECENT", unproven)])
        linked, unmatched = audit_pair(previous, current)
        self.assertEqual(linked, link(previous, current))
        self.assertEqual(len(unmatched), 5)
        for identifier, reason, state in (
            (outside, "OUTSIDE_START", "SAME"),
            (renamed, "LABEL_CHANGE", "CHANGED"),
            (end_missing, "OUTSIDE_START", "UNKNOWN"),
            (unproven, "UNPROVEN_LINK", "UNKNOWN"),
        ):
            with self.subTest(identifier=identifier):
                self.assertEqual(unmatched[(ANCHOR, identifier, SESSION)], {
                    "reason": reason, "end_label_state": state, "conditional_price": True,
                })
        self.assertEqual(unmatched[(ANCHOR, A, LATER)]["reason"], "OFF_PHASE")

    def test_previous_priced_keys_have_distinct_gap_causes(self):
        previous = {key: key for key in ("EXIT", "UNK", "CHG", "NO", "NONE", "OK")}
        current = {
            "UNK": {"security_id": None},
            "CHG": {"security_id": "NEW"},
            "NO": {"security_id": "NO", "scheduled": False},
            "NONE": {"security_id": "NONE", "scheduled": True, "price": None},
            "OK": {"security_id": "OK", "scheduled": True, "price": 10},
        }
        self.assertEqual(_gaps(previous, current), {
            "previous_priced": 6, "continued_priced": 1, "gap_exit": 1, "gap_unknown_cusip": 1,
            "gap_changed_cusip": 1, "gap_no_assignment": 1, "gap_no_price": 1,
        })

    def test_query_discloses_status_only_and_reads_two_dates(self):
        previous, current = frames([assignment(), assignment(B)])
        previous["funds"].append(fund("OUT", B))
        current["funds"].append(fund("OUT", B))
        requests = []

        class Sample:
            FIRST = LAST = ANCHOR

            @staticmethod
            def dates(asof):
                return [ANCHOR, END]

            @staticmethod
            def frames(asof, root, *, include, first):
                requests.append((asof, include, first))
                yield previous
                yield current

        Sample.END = END
        for kwargs, expected_reason in (
            ({"issue": A}, "CONDITIONAL"),
            ({"issue": B}, "OUTSIDE_START"),
            ({"ticker": "AA"}, "CONDITIONAL"),
        ):
            with self.subTest(kwargs=kwargs):
                response = query(Sample(), None, ANCHOR, **kwargs)
                self.assertEqual(response["reason"], expected_reason)
                self.assertEqual(response["trading_status"], "UNKNOWN")
                self.assertNotIn("price", response)
                self.assertNotIn("security_id", response)
        self.assertEqual(requests, [(END, ("nominal", "funds"), ANCHOR)] * 3)

    def test_strict_availability_requires_timely_received_version(self):
        cutoff = datetime(2020, 2, 3, 21, tzinfo=UTC)
        timely = datetime(2020, 2, 3, 20, 59, tzinfo=UTC)
        late = datetime(2020, 2, 3, 21, 1, tzinfo=UTC)
        self.assertTrue(feed.available(cutoff, timely, timely))
        self.assertFalse(feed.available(cutoff, late, timely))
        self.assertFalse(feed.available(cutoff, timely, late))
        self.assertFalse(feed.available(cutoff, timely, None))


if __name__ == "__main__":
    unittest.main()
