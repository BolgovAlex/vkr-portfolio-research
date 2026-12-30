"""Проверки повторов, отдельного регистра и префикса на вымышленных событиях"""

import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from register import advance, final_rows
from run import audit, pairs


def phase(when, state="PENDING", cash="UNKNOWN", ticker="ZZ2"):
    number = "0" if state == "REPLACED" else "UNKNOWN"
    return dict(
        ticker=ticker, day=when, state=state, event_id="TEST/X", kind="CONVERSION", successor="ZZ3",
        cash_claim=cash, whole_claim=number, fraction_claim=number, special_claim=number,
        free_cash_delta="0", successor_available_delta="0",
    )


class RegisterTests(unittest.TestCase):
    def test_shared_edge_preserves_one_pending_and_one_replacement(self):
        first = phase("2010-11-30")
        last = phase("2010-12-02", "REPLACED", "39/2")
        before, seen1 = advance({}, "2010-10-29", "2010-11-30", [first])
        after, seen2 = advance(before, "2010-11-30", "2010-12-31", [first, last])
        self.assertEqual([row["observation"] for row in [*seen1, *seen2]],
                         ["NEW_EVENT", "SHARED_EDGE_REPEAT", "NEW_STATE"])
        self.assertEqual(list(before["TEST/X"]), ["2010-11-30"])
        self.assertEqual(list(after["TEST/X"]), ["2010-11-30", "2010-12-02"])
        current, = final_rows(after)
        self.assertEqual((current["state"], current["distinct_phases"], current["cash_claim"],
                          current["free_cash_delta"]), ("REPLACED", 2, "39/2", "0"))

    def test_rejects_conflicting_repeats_without_editing_prior_register(self):
        first = phase("2010-11-30")
        before, _ = advance({}, "2010-10-29", "2010-11-30", [first])
        frozen = deepcopy(before)
        with self.assertRaisesRegex(ValueError, "SHARED_EDGE_CONFLICT"):
            advance(before, "2010-11-30", "2010-12-31", [dict(first, cash_claim="1")])
        with self.assertRaisesRegex(ValueError, "REPEAT_AWAY_FROM_SHARED_EDGE"):
            advance(before, "2010-10-29", "2010-11-30", [first])
        with self.assertRaisesRegex(ValueError, "EVENT_ID_CONFLICT"):
            advance(before, "2010-11-30", "2010-12-31", [phase("2010-12-02", ticker="OTHER")])
        self.assertEqual(before, frozen)

    def test_streaming_window_and_receipt_ignore_restricted_individual_fields(self):
        first_signal, second_signal = pairs.signals()[:2]
        starts = pairs.span(second_signal)
        days = pairs.tape.dates(second_signal)
        following = dict(zip(days, days[1:]))
        first_last_end = starts[-1]
        pending = phase(first_last_end)
        replacement = phase(following[first_last_end], "REPLACED", "9/2")
        fake_path = Path("unused-synthetic")
        marker = 1234567.875
        requests = []

        def synthetic_blocks(asof, root):
            self.assertEqual(root, fake_path)
            requests.append(asof)
            for start in pairs.span(asof):
                end = following[start]
                events = [p for p in (pending, replacement) if start <= p["day"] <= end]
                yield start, end, [dict(
                    start=start, end=end, ticker="ZZ2", end_status="SEEN", crossing=bool(events),
                    factor=marker, endpoint=marker, left="synthetic", right="synthetic",
                )], events

        with patch.object(pairs, "blocks", side_effect=synthetic_blocks):
            first = audit(fake_path, first_signal)
            extended = audit(fake_path, second_signal)
        self.assertEqual(requests, [first_signal, second_signal])
        self.assertEqual(first["windows"], extended["windows"][:1])
        self.assertEqual(first["months"], extended["months"][:60])
        self.assertEqual(first["windows"][0]["last_end"], first_last_end)
        self.assertEqual(first["register"][0]["state"], "PENDING")
        self.assertEqual(extended["register"][0]["state"], "REPLACED")
        self.assertEqual(extended["months"][-1]["shared_edge_repeats"], 1)
        self.assertEqual(extended["windows"][-1]["unique_event_ids_in_window"], 1)
        for report in (first, extended):
            self.assertNotIn(str(marker), json.dumps(report))
            self.assertNotIn("TEST/X", json.dumps(report))
