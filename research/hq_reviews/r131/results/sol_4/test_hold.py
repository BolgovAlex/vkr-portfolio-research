"""Авторские пробы старой оценки, стыка и переноса единицы"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r131 import feed
from r131.results.sol_4.hold import QUOTE, assess_holding

START, END, EDGE = "2021-10-29", "2021-11-30", "2021-12-01"
KEY = "SYNTHETIC_1"


def paths(start=START, end=END, edge=EDGE, *, other=10):
    calendar = feed.sessions(edge)
    days = calendar[calendar.index(start) + 1:]
    old = [
        {
            "anchor": start, "security_id": KEY, "date": day, "kind": "path",
            "price": 10, "quote": QUOTE, "factor": 1, "basis_failure": False,
        }
        for day in days
    ]
    old.append(old[0] | {"kind": "entry", "event": "no_recorded_event"})
    new = [
        old[-2] | {
            "anchor": end, "price": other, "kind": kind, "event": "no_recorded_event",
        }
        for kind in ("entry", "path")
    ]
    return days, old, new


class HoldTest(unittest.TestCase):
    def test_equal_edge_and_price_conflict_preserve_old_subtotal(self):
        for other, transfer, reason in ((10, "UNCHANGED", "OK"), (10.01, "UNKNOWN", "PRICE_CONFLICT")):
            with self.subTest(other=other):
                days, old, new = paths(other=other)
                result = assess_holding(START, END, KEY, 5, days, old, new, [], "OK")
                self.assertEqual((result.transfer, result.reason, result.old_value), (transfer, reason, 50))
                if reason == "PRICE_CONFLICT":
                    self.assertEqual(result.first_day, EDGE)

    def test_missing_counterpart_is_a_stitch_gap_with_known_old_value(self):
        days, old, _ = paths()
        result = assess_holding(START, END, KEY, 5, days, old, [], [], "OK")
        self.assertEqual((result.reason, result.first_day, result.first_reason),
                         ("NO_PATH", EDGE, "NO_NEXT_EDGE_PATH"))
        self.assertEqual(result.old_value, 50)

    def test_old_missing_session_and_missing_intermediate_mark_are_distinct(self):
        days, old, new = paths()
        hole = old[1]["date"]
        absent = assess_holding(START, END, KEY, 5, days, old[:1] + old[2:], new, [], "OK")
        self.assertEqual((absent.reason, absent.first_day, absent.old_value), ("OLD_CALENDAR_GAP", hole, None))
        marked = list(old)
        marked[1] = marked[1] | {"price": None}
        partial = assess_holding(START, END, KEY, 5, days, marked, new, [], "OK")
        self.assertEqual(partial.transfer, "UNKNOWN")
        self.assertEqual((partial.first_reason, partial.first_day, partial.old_value), ("OLD_MARK_UNKNOWN", hole, 50))

    def test_putative_change_without_evidence_blocks_old_quantity(self):
        days, old, new = paths()
        old[2] = old[2] | {"factor": 2}
        result = assess_holding(START, END, KEY, 5, days, old, new, [], "OK")
        self.assertEqual(result.reason, "UNCONFIRMED_FACTOR_CHANGE")
        self.assertIsNone(result.old_value)

    def test_confirmed_conversion_is_distinct_from_whole_share_transfer(self):
        days, old, new = paths()
        evidence = {
            "old_price": Fraction(10), "old_price_basis": "OLD_ANCHOR",
            "old_full_price_path": True, "old_holder_multiplier": Fraction(3, 2),
            "quantity_ok": True, "value_ok": True, "documented_split": True,
            "new_units_per_old_anchor_unit": Fraction(3, 2), "reason": "OK",
        }
        with patch("r131.results.sol_4.hold.holding_evidence", return_value=evidence):
            whole = assess_holding(START, END, KEY, 2, days, old, new, [], "OK")
            fractional = assess_holding(START, END, KEY, 1, days, old, new, [], "OK")
        self.assertEqual(whole.transfer, "ADJUSTED")
        self.assertEqual((fractional.transfer, fractional.reason), ("UNKNOWN", "FRACTIONAL_AFTER_CHANGE"))
        self.assertEqual(whole.old_value, 20)

    def test_censor_does_not_supply_first_shared_session(self):
        start, end = "2021-11-30", "2021-12-31"
        days, old, _ = paths(start, end, end)
        result = assess_holding(start, end, KEY, 5, days, old, [], [], "RIGHT_CENSORED")
        self.assertEqual((result.transfer, result.old_value), ("CENSORED", 50))


if __name__ == "__main__":
    unittest.main()
