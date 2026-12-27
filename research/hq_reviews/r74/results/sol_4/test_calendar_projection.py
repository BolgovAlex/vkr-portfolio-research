"""Проверки области видимости и доступности на вымышленных ценовых ключах."""

import unittest
from copy import deepcopy
from fractions import Fraction

from calendar_projection import ProjectionFrame, calendar_projection


class CalendarProjectionTests(unittest.TestCase):
    def setUp(self):
        self.signal1 = "2020-01-02"
        self.close1 = "2020-01-03"
        self.signal2 = "2020-01-06"
        self.close2 = "2020-01-07"
        self.issue = "SYNTHETIC.PRICE"
        self.gap = "SYNTHETIC.GAP"
        self.levels = {"0": "3/2", "1": "1", "2": "1/2"}
        self.layout = {
            "windows": [
                {"signal": self.signal1, "execution": self.close1, "end": self.signal2, "sessions": "2"},
                {"signal": self.signal2, "execution": self.close2, "end": self.close2, "sessions": "1"},
            ],
            "sessions": [
                {"signal": self.signal1, "date": self.close1},
                {"signal": self.signal1, "date": self.signal2},
                {"signal": self.signal2, "date": self.close2},
            ],
            "marks": [
                {"signal": signal, "next_session": first, "security_id": self.issue, "nominal_mark_admitted": "1"}
                for signal, first in ((self.signal1, self.close1), (self.signal2, self.close2))
            ],
            "closes": [
                {"signal": signal, "date": day, "security_id": issue, "admissible": status}
                for signal, day, issue, status in (
                    (self.signal1, self.close1, self.issue, "OK"),
                    (self.signal1, self.signal2, self.issue, "OK"),
                    (self.signal1, self.signal2, self.gap, "UNKNOWN"),
                    (self.signal2, self.close2, self.issue, "OK"),
                )
            ],
            "execution": [
                {"signal": signal, "date": day, "security_id": self.issue, "admissible": "OK"}
                for signal, day in ((self.signal1, self.close1), (self.signal2, self.close2))
            ],
            "conditional": [
                {"signal": self.signal1, "date": self.signal2, "security_id": self.gap,
                 "scheduled": "2020-01-08", "scenario": "PLAN_CLOSE_3"},
            ],
        }
        self.prices = [
            self.projection("signal", self.signal1, self.signal1, self.issue, 100),
            self.projection("close", self.signal1, self.close1, self.issue, 110),
            self.projection("execution", self.signal1, self.close1, self.issue, 110),
            self.projection("close", self.signal1, self.signal2, self.issue, 111),
            self.projection("close", self.signal1, self.signal2, self.gap, None),
            self.projection("conditional_close", self.signal1, self.signal2, self.gap, 120, "SCENARIO_ONLY"),
            self.projection("signal", self.signal2, self.signal2, self.issue, 111),
            self.projection("close", self.signal2, self.close2, self.issue, 104),
            self.projection("execution", self.signal2, self.close2, self.issue, 104),
        ]
        self.scales = [
            {"date": day, "regime": regime, "scale": scale}
            for day in (self.signal1, self.close1, self.signal2, self.close2)
            for regime, scale in self.levels.items()
        ]

    def projection(self, phase, signal, day, issue, cents, status=None):
        return {
            "phase": phase, "signal": signal, "date": day, "security_id": issue,
            "status": status or ("UNKNOWN" if cents is None else "OK"),
            "source_cents": "" if cents is None else str(cents),
            **{f"m{mode}_cents": "" if cents is None else str(round(cents * Fraction(scale)))
               for mode, scale in self.levels.items()},
        }

    def test_all_phases_aliases_and_unknowns_on_synthetic_calendar(self):
        original = deepcopy((self.prices, self.scales, self.layout))
        result = calendar_projection(self.prices, self.scales, self.layout)
        summary = result["summary"]
        self.assertEqual((summary["dates"], summary["signals"], summary["following_sessions"]), (4, 2, 3))
        self.assertEqual((summary["ordinary_checks"], summary["known_checks"], summary["unknown_checks"]), (32, 28, 4))
        self.assertEqual((summary["prefix_matches"], summary["conditional_stops"]), (32, 4))
        self.assertEqual((summary["signal_close_known"], summary["execution_close_known"]), (1, 2))
        self.assertEqual(summary["equal_to_nominal_by_regime"], {"source": 7, "0": 0, "1": 7, "2": 0})
        self.assertEqual((self.prices, self.scales, self.layout), original)
        self.assertEqual(len(result["rows"]["projection_unknown.csv"]), 1)
        self.assertEqual(result["rows"]["projection_unknown.csv"][0]["security_id"], self.gap)
        for item in result["rows"]["conditional_exclusion.csv"]:
            self.assertEqual((item["ordinary_status"], item["conditional_status"]), ("UNKNOWN", "STOP"))

    def test_cut_has_no_future_inputs_even_if_future_values_change(self):
        now = ("close", self.signal1, self.close1, self.issue)
        future = ("close", self.signal1, self.signal2, self.issue)
        wrong_phase = ("execution", self.signal1, self.close1, self.issue)
        price_now, price_future = self.prices[1], self.prices[3]
        frame = ProjectionFrame(
            {now: price_now, future: price_future},
            {(self.close1, "0"): "3/2", (self.signal2, "0"): "3/2"},
            {now: "OK", future: "OK"},
        )
        altered = ProjectionFrame(
            {now: price_now, future: self.projection(*future, None)},
            {(self.close1, "0"): "3/2", (self.signal2, "0"): "10"},
            {now: "OK", future: "UNKNOWN"},
        )
        prefix = frame.prefix(self.close1)
        self.assertEqual(prefix, altered.prefix(self.close1))
        self.assertEqual(set(prefix.prices), {now})
        self.assertEqual(set(prefix.expected), {now})
        self.assertEqual(set(prefix.scales), {(self.close1, "0")})
        self.assertEqual(prefix.select(now, "0"), frame.select(now, "0"))
        self.assertEqual(prefix.select(now, "0")["cents"], 165)
        self.assertEqual(prefix.select(future, "0"), {"status": "STOP", "reason": "DATE_AFTER_PREFIX"})
        self.assertEqual(prefix.select(wrong_phase, "0"), {"status": "STOP", "reason": "KEY_OUTSIDE_LAYOUT"})

    def test_availability_conflict_is_local_to_the_requested_key(self):
        current = ("close", self.signal1, self.close1, self.issue)
        other = ("close", self.signal1, self.signal2, self.issue)
        frame = ProjectionFrame(
            {current: self.prices[1], other: self.prices[3]}, {},
            {current: "UNKNOWN", other: "OK"},
        )
        self.assertEqual(frame.select(current, "source"), {"status": "STOP", "reason": "AVAILABILITY_CONFLICT"})
        self.assertEqual(frame.select(other, "source")["status"], "OK")

    def test_price_disagreement_across_phases_is_rejected(self):
        self.prices[2] = self.projection("execution", self.signal1, self.close1, self.issue, 120)
        with self.assertRaisesRegex(ValueError, "Расходятся цены на стыке фаз"):
            calendar_projection(self.prices, self.scales, self.layout)


if __name__ == "__main__":
    unittest.main()
