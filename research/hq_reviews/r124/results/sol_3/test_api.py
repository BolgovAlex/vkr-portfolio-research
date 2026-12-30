"""Авторские проверки изоляции дат и связи с точной меткой"""

import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import CLAIM_FIELDS, UNKNOWN, transitions


def event(when, ticker="AAA-OLD", **fields):
    return dict(
        dict(day=when, ticker=ticker, event_id=f"{ticker}/synthetic", kind="CONVERSION",
             state="PENDING", successor="BBB", **dict.fromkeys(CLAIM_FIELDS, UNKNOWN),
             free_cash_delta="0", successor_available_delta="0"),
        **fields,
    )


class TransitionsTests(unittest.TestCase):
    def test_api_imports_under_arbitrary_name(self):
        spec = spec_from_file_location("r124_standalone", Path(__file__).with_name("api.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.transitions("2001-01-31", {}, []), {})

    def test_pending_is_replaced_without_addition_and_inputs_stay_unchanged(self):
        history = {"2001-01-31": {"AAA-OLD", "UNTRACKED"}, "2001-02-28": {"BBB"}}
        pending = event("2001-02-26")
        final = event("2001-02-27", state="REPLACED", cash_claim="39", whole_claim="0",
                      fraction_claim="3/4", special_claim="0")
        rows = [final, pending]
        before = deepcopy((history, rows))
        first = transitions("2001-02-26", {"2001-01-31": history["2001-01-31"]}, [pending])
        self.assertEqual(first["AAA-OLD"], dict(last_seen="2001-01-31", exit_day=None, event=pending))
        current = transitions("2001-02-28", history, rows)
        self.assertEqual(current, {"AAA-OLD": dict(
            last_seen="2001-01-31", exit_day="2001-02-28", event=final,
        )})
        current["AAA-OLD"]["event"]["cash_claim"] = "0"
        self.assertEqual((history, rows), before)

    def test_literal_ticker_and_return_to_roster(self):
        history = {"2001-01-31": {"AAA-NEW", "AAA-OLD"}, "2001-02-28": {"AAA-NEW"},
                   "2001-03-30": {"AAA-OLD"}, "2001-04-30": {"AAA-OTHER"}}
        rows = [event("2001-02-26", ticker="AAA"), event("2001-02-26")]
        current = transitions("2001-04-30", history, rows)
        self.assertEqual(list(current), ["AAA", "AAA-OLD"])
        self.assertEqual((current["AAA"]["last_seen"], current["AAA"]["exit_day"]), (None, None))
        self.assertEqual((current["AAA-OLD"]["last_seen"], current["AAA-OLD"]["exit_day"]),
                         ("2001-03-30", "2001-04-30"))
        prefix = {day: members for day, members in history.items() if day <= "2001-03-30"}
        self.assertIsNone(transitions("2001-03-30", prefix, rows)["AAA-OLD"]["exit_day"])

    def test_venue_keeps_no_imputed_cash_or_stock(self):
        venue = dict(day="2001-01-15", ticker="AAA", event_id="venue", kind="VENUE",
                     state=UNKNOWN, successor="")
        row = transitions("2001-01-31", {"2001-01-31": {"BBB"}}, [venue])["AAA"]
        self.assertEqual(row["event"], venue)
        self.assertNotIn("cash_claim", row["event"])
        self.assertIsNone(row["exit_day"])

    def test_rejects_future_slices_and_events_even_if_unlinked(self):
        with self.assertRaisesRegex(ValueError, "roster_history: FUTURE_DAY"):
            transitions("2001-01-30", {"2001-01-31": set()}, [])
        with self.assertRaisesRegex(ValueError, "events .* FUTURE_DAY"):
            transitions("2001-01-30", {}, [event("2001-01-31")])

    def test_rejects_duplicate_day_invalid_amount_and_missing_structure(self):
        row = event("2001-01-15")
        altered = dict(row, event_id="different/event")
        with self.assertRaisesRegex(ValueError, "DUPLICATE_TICKER_DAY"):
            transitions("2001-01-31", {}, [row, altered])
        with self.assertRaisesRegex(ValueError, "CONFLICTING_EVENT_ID"):
            transitions("2001-01-31", {}, [row, dict(row, day="2001-01-16", ticker="OTHER")])
        for bad, reason in [
            (dict(row, cash_claim="-1"), "NEGATIVE_CLAIM"),
            (dict(row, cash_claim="1/0"), "INVALID_FRACTION"),
            (dict(row, whole_claim="1/4"), "EXPECTED_WHOLE_SHARES"),
            (dict(row, fraction_claim="5/4"), "EXPECTED_FRACTIONAL_REMAINDER"),
            (dict(row, free_cash_delta=False), "INVALID_FRACTION"),
            ({key: value for key, value in row.items() if key != "special_claim"}, "INVALID_FRACTION"),
        ]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                transitions("2001-01-31", {}, [bad])
        with self.assertRaisesRegex(ValueError, "INVALID_TICKER_SET"):
            transitions("2001-01-31", {"2001-01-31": ["AAA"]}, [row])
        with self.assertRaisesRegex(ValueError, "INVALID_ISO_DATE"):
            transitions("20010131", {}, [row])
