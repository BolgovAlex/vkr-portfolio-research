"""Авторские проверки одноинтервального интерфейса R125"""

import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import UNKNOWN, resolve


def row(ticker, status="SEEN", crossing=False, start="2010-10-29", end="2010-11-30"):
    return dict(start=start, end=end, ticker=ticker, end_status=status, crossing=crossing)


def event(ticker, date, state="PENDING", event_id=None):
    return dict(ticker=ticker, day=date, state=state, event_id=event_id or f"TEST/{ticker}")


class ResolveTests(unittest.TestCase):
    def test_api_imports_under_arbitrary_name(self):
        spec = spec_from_file_location("r125_independent", Path(__file__).with_name("api.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.resolve([], []), {})

    def test_crossings_and_exits_preserve_exact_keys(self):
        rows = [row("ZZ2", "OUTSIDE"), row("ZZ2-NEXT"), row("ZZ3", "NO_CLOSE", True),
                row("ZZ4", "OUTSIDE", True), row("ZZ5", "NO_CLOSE")]
        events = [event("ZZ3", "2010-10-29"), event("ZZ4", "2010-11-30", "REPLACED")]
        before = deepcopy((rows, events))
        result = resolve(rows, events)
        self.assertEqual(list(result), ["ZZ2", "ZZ3", "ZZ4"])
        self.assertEqual(result["ZZ2"], dict(left_index=True, event=None, state=UNKNOWN))
        self.assertEqual(result["ZZ3"], dict(left_index=False, event=events[0], state="PENDING"))
        self.assertEqual(result["ZZ4"], dict(left_index=True, event=events[1], state="REPLACED"))
        result["ZZ3"]["event"]["state"] = "EDITED_TEST"
        self.assertEqual((rows, events), before)

    def test_last_event_state_from_date_without_summing(self):
        earlier = dict(event("ZZ2", "2010-11-01"), cash_claim=UNKNOWN)
        current = dict(event("ZZ2", "2010-11-02", "REPLACED"), cash_claim="7/4")
        state = resolve([row("ZZ2", "OUTSIDE", True)], [current, earlier])["ZZ2"]
        self.assertEqual(state["event"], current)
        self.assertEqual(state["state"], "REPLACED")

    def test_rejects_mask_conflicts_and_events_without_rows(self):
        with self.assertRaisesRegex(ValueError, "CROSSING_MASK_CONFLICT"):
            resolve([row("ZZ2", crossing=True)], [])
        with self.assertRaisesRegex(ValueError, "CROSSING_MASK_CONFLICT"):
            resolve([row("ZZ2")], [event("ZZ2", "2010-11-30")])
        with self.assertRaisesRegex(ValueError, "EVENT_WITHOUT_START_ROW"):
            resolve([row("ZZ2", crossing=True)], [event("ZZ2-NEXT", "2010-11-30")])

    def test_rejects_invalid_structure_dates_and_duplicates(self):
        with self.assertRaisesRegex(ValueError, "DUPLICATE_TICKER"):
            resolve([row("ZZ2"), row("ZZ2")], [])
        with self.assertRaisesRegex(ValueError, "DIFFERING_OR_INVALID_PAIR_DATES"):
            resolve([row("ZZ2"), row("ZZ3", end="2010-11-29")], [])
        with self.assertRaisesRegex(ValueError, "INVALID_MASK_OR_END_STATUS"):
            resolve([row("ZZ2", crossing=1)], [])
        with self.assertRaisesRegex(ValueError, "INVALID_EVENT_HEADER"):
            resolve([row("ZZ2", crossing=True)], [dict(event("ZZ2", "2010-11-30"), state=None)])
        for when in ("2010-10-28", "2010-12-01"):
            with self.subTest(when=when), self.assertRaisesRegex(ValueError, "EVENT_OUTSIDE_PAIR"):
                resolve([row("ZZ2", crossing=True)], [event("ZZ2", when)])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_EVENT_DAY"):
            resolve([row("ZZ2", crossing=True)],
                    [event("ZZ2", "2010-11-30"), event("ZZ2", "2010-11-30", "REPLACED")])
