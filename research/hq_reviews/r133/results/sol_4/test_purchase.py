"""Авторские проверки на вымышленных ценах и долях"""

import json
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.feed import FIELDS
from r132.feed import size_at
from r133 import feed
from r133.results.sol_4.api import purchase

BOOK_DAY = "2021-10-29"
CLOSE = "2021-11-30"
QUOTE = "conditional_nominal_vendor_close"


def quote(anchor, day, kind="path", price=10, factor=1):
    return {
        "anchor": anchor, "date": day, "kind": kind, "security_id": "TEST_ID_A",
        "price": price, "quote": QUOTE, "factor": factor, "basis_failure": False,
        "event": "no_recorded_event",
    }


def setup(day=BOOK_DAY, end=CLOSE):
    sessions = feed.sessions(feed.END)
    span = sessions[sessions.index(day):sessions.index(end) + 1]
    job = {"day": day, "end": end, "keys": ("TEST_A", "TEST_B")}
    signal = {
        "day": day,
        "members": {
            name: {"cusip": f"TEST_ID_{name[-1]}", "permno": None, "values": dict.fromkeys(FIELDS, 1)}
            for name in ("TEST_A", "TEST_B", "TEST_C")
        },
    }
    nominal = [quote(day, span[1], "entry"), *(quote(day, d) for d in span[1:])]
    frame = {"start": day, "day": end, "span": span, "nominal": nominal, "actions": []}
    following = None
    if end != feed.END:
        rest = sessions[sessions.index(end):]
        shared = rest[1]
        following = {
            "start": end, "day": feed.END, "span": rest,
            "nominal": [quote(day, shared), quote(end, shared, "entry"), quote(end, shared)],
            "actions": [],
        }
    return job, signal, frame, following


def attempt(inputs, x=(0.35, 0), nav=100):
    job, signal, frame, following = inputs
    size = size_at(job, signal, x, nav, frame, 0)
    return purchase(job, {"x": x, "nav": nav}, signal, size, frame, following)


class PurchaseTest(unittest.TestCase):
    def test_exact_whole_boundary_uses_actual_capital(self):
        inputs = setup()
        for capital, wanted in ((99.99, 0), (100, 1), (100.01, 1)):
            with self.subTest(capital=capital):
                answer = attempt(inputs, (0.1, 0), capital)
                row = answer["private"]["positions"]["TEST_A"]
                self.assertEqual(row["quantity"], wanted)
                self.assertEqual(row["quantity_reason"], "OK" if wanted else "BELOW_ONE_SHARE")
                self.assertEqual(row["quantity_known_from_session"], inputs[2]["span"][1])
                self.assertEqual(answer["public"]["transferred"], wanted)
                self.assertEqual(row["transfer"]["carried_quantity"], wanted or None)

    def test_missing_price_and_tiny_positive_target(self):
        inputs = setup()
        answer = attempt(inputs, (0.35, 1e-14))
        public, private = answer["public"], answer["private"]
        self.assertEqual(public, {
            "targets": 2, "positive": 1, "missing": 1, "zero": 0, "transferred": 1,
            "censored": 0, "transfer_unknown": 0,
        })
        row = private["positions"]["TEST_B"]
        self.assertEqual(Fraction(row["budget_usd"]), Fraction(1, 10**12))
        self.assertEqual((row["quantity"], row["quantity_reason"]), (None, "NO_ENTRY"))
        self.assertEqual(row["entry_checked_session"], inputs[2]["span"][1])
        self.assertIsNone(row["quantity_known_from_session"])
        self.assertIsNone(row["nominal_usd"])
        self.assertEqual(private["execution"], "UNKNOWN")
        self.assertEqual(json.loads(json.dumps(answer, allow_nan=False)), answer)

    def test_invalid_entry_quote_is_unknown_without_replacement(self):
        inputs = setup()
        inputs[2]["nominal"][0]["quote"] = "unconfirmed"
        answer = attempt(inputs)
        row = answer["private"]["positions"]["TEST_A"]
        self.assertEqual((row["quantity"], row["quantity_reason"]), (None, "QUOTE_UNKNOWN"))
        self.assertEqual(answer["public"]["missing"], 1)

    def test_duplicate_entry_is_rejected(self):
        job, signal, frame, following = setup()
        x = (0.35, 0)
        size = size_at(job, signal, x, 100, frame, 0)
        conflict = frame["nominal"][0] | {"price": 11}
        frame["nominal"].append(conflict)
        with self.assertRaises(ValueError):
            purchase(job, {"x": x, "nav": 100}, signal, size, frame, following)

    def test_money_splits_and_negative_reserve(self):
        inputs = setup()
        before = deepcopy(inputs)
        result = attempt(inputs, (0.35, 0.2))
        private = result["private"]
        self.assertEqual(private["money_usd"], {
            "cash": "45", "unpriced": "20", "rounding": "5", "whole": "30",
            "buy_fee": "9/1000", "reserve": "49991/1000",
        })
        self.assertEqual(private["reserve_status"], "OK")
        shortage = attempt(inputs, (1, 0))["private"]
        self.assertEqual(shortage["money_usd"]["reserve"], "-3/100")
        self.assertEqual(shortage["reserve_status"], "STOP")
        self.assertEqual(inputs, before)

    def test_named_quantity_must_match_size_and_dates_must_be_adjacent(self):
        job, signal, frame, following = setup()
        x = (0.35, 0)
        size = size_at(job, signal, x, 100, frame, 0)
        wrong = size | {"quantities": size["quantities"] | {"TEST_A": 4}}
        args = {"x": x, "nav": 100}, signal
        with self.assertRaisesRegex(ValueError, "PURCHASE_QUANTITY_MISMATCH"):
            purchase(job, *args, wrong, frame, following)
        with self.assertRaisesRegex(ValueError, "PURCHASE_BALANCE_MISMATCH"):
            purchase(job, *args, size | {"reserve": Fraction(0)}, frame, following)
        with self.assertRaises(ValueError):
            purchase(job | {"end": "2021-11-01"}, *args, size, frame, following)

    def test_incomplete_old_path_retains_quantity_and_first_missing_session(self):
        inputs = setup()
        frame = inputs[2]
        missing = frame["span"][4]
        frame["nominal"] = [row for row in frame["nominal"] if row["date"] != missing]
        answer = attempt(inputs)
        transfer = answer["private"]["positions"]["TEST_A"]["transfer"]
        self.assertEqual(answer["public"]["positive"], 1)
        self.assertEqual(answer["public"]["transfer_unknown"], 1)
        self.assertEqual(transfer["first_reason"], "MISSING_OLD_SESSION")
        self.assertEqual(transfer["first_unsupported_session"], missing)

    def test_missing_session_in_calendar_is_unknown(self):
        inputs = setup()
        missing = inputs[2]["span"].pop(4)
        answer = attempt(inputs)
        transfer = answer["private"]["positions"]["TEST_A"]["transfer"]
        self.assertEqual(transfer["first_reason"], "OLD_FRAME_GAP")
        self.assertEqual(transfer["first_unsupported_session"], missing)
        self.assertEqual(answer["public"]["positive"], 1)

    def test_shared_price_conflict_preserves_assignment(self):
        inputs = setup()
        for row in inputs[3]["nominal"]:
            if row["anchor"] == CLOSE:
                row["price"] = 20
        answer = attempt(inputs)
        self.assertEqual(answer["public"]["transfer_unknown"], 1)
        private = answer["private"]
        row = private["positions"]["TEST_A"]
        self.assertEqual(row["quantity"], 3)
        self.assertEqual(row["transfer"]["reason"], "PRICE_CONFLICT")
        self.assertEqual(row["transfer"]["first_unsupported_session"], private["common_session"])
        self.assertEqual(row["transfer"]["old_value_usd"], "30")

    def test_new_marks_after_shared_session_do_not_change_answer(self):
        inputs = setup()
        expected = attempt(inputs)
        following = inputs[3]
        following["nominal"].append(quote(CLOSE, following["span"][2], price=1000))
        self.assertEqual(attempt(inputs), expected)

    def test_factor_requires_documented_event(self):
        inputs = setup()
        split_day = inputs[2]["span"][4]
        for row in inputs[2]["nominal"] + inputs[3]["nominal"]:
            if row["anchor"] == BOOK_DAY and row["date"] >= split_day:
                row["factor"] = 2
            if row["anchor"] == CLOSE:
                row["price"] = 5
        row = attempt(inputs)["private"]["positions"]["TEST_A"]
        self.assertEqual(row["transfer"]["first_reason"], "UNCONFIRMED_FACTOR_CHANGE")
        self.assertEqual(row["quantity"], 3)

        inputs[2]["actions"].append({
            "source": "base", "day": split_day, "date": split_day, "signal_date": BOOK_DAY,
            "security_id": "TEST_ID_A", "source_symbol": "TEST_A", "event_type": "splits",
            "event_status": "quantity_split_with_document", "split_ratio": 2, "basis_failure": False,
        })
        answer = attempt(inputs)
        self.assertEqual(answer["public"]["transferred"], 1)
        transfer = answer["private"]["positions"]["TEST_A"]["transfer"]
        self.assertEqual((transfer["status"], transfer["carried_quantity"]), ("ADJUSTED", 6))

    def test_final_month_is_censored_with_known_old_value(self):
        answer = attempt(setup(CLOSE, feed.END))
        self.assertEqual(answer["public"]["censored"], 1)
        self.assertEqual(answer["public"]["transfer_unknown"], 0)
        self.assertIsNone(answer["private"]["common_session"])
        transfer = answer["private"]["positions"]["TEST_A"]["transfer"]
        self.assertEqual(transfer["first_reason"], "RIGHT_CENSORED")
        self.assertEqual(transfer["checked_through"], feed.END)
        self.assertIsNone(transfer["first_unsupported_session"])
        self.assertEqual(transfer["old_value_usd"], "30")

    def test_missing_following_before_final_is_unknown(self):
        job, signal, frame, _ = setup()
        answer = attempt((job, signal, frame, None))
        self.assertEqual(answer["public"]["transfer_unknown"], 1)
        self.assertEqual(answer["public"]["censored"], 0)
        transfer = answer["private"]["positions"]["TEST_A"]["transfer"]
        self.assertEqual(transfer["reason"], "NO_FOLLOWING")
        self.assertEqual(transfer["first_reason"], "NO_FOLLOWING")
        self.assertEqual(transfer["checked_through"], CLOSE)
        self.assertEqual(transfer["first_unsupported_session"], answer["private"]["common_session"])

    def test_empty_goals_keep_cash_and_have_no_transfer(self):
        answer = attempt(setup(), (0, 0))
        self.assertTrue(all(v == 0 for v in answer["public"].values()))
        self.assertEqual(answer["private"]["money_usd"]["reserve"], "100")
        self.assertEqual(answer["private"]["positions"], {})


if __name__ == "__main__":
    unittest.main()
