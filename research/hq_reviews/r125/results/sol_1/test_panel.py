import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import OUTSIDE, WINDOW, panel
from run import _counts, _return_indices, decision_panels


CALENDAR = [f"{1990 + index // 12:04d}-{index % 12 + 1:02d}-28" for index in range(WINDOW + 3)]
STARTS = CALENDAR[:WINDOW]


def pair(index, ticker, factor):
    return {
        "start": CALENDAR[index],
        "end": CALENDAR[index + 1],
        "ticker": ticker,
        "factor": factor,
    }


def empty_months():
    return {start: {} for start in STARTS}


class PanelTest(unittest.TestCase):
    def test_exact_key_and_three_distinct_states(self):
        months = empty_months()
        months[STARTS[0]]["ZZ"] = pair(0, "ZZ", 1.0)
        months[STARTS[1]]["ZZ"] = {**pair(1, "ZZ", None), "endpoint": 0.6}
        months[STARTS[2]]["ZZ-OLD"] = pair(2, "ZZ-OLD", 1.2)
        months[STARTS[-1]]["ZZ"] = pair(WINDOW - 1, "ZZ", 0.75)
        members = {"ZZ", "ZZ-NEW"}
        original = deepcopy(months)
        matrix = panel(STARTS, months, members)
        self.assertEqual(list(matrix), ["ZZ", "ZZ-NEW"])
        self.assertEqual(matrix["ZZ"], [0.0, None] + [OUTSIDE] * 57 + [-0.25])
        self.assertEqual(matrix["ZZ-NEW"], [OUTSIDE] * WINDOW)
        self.assertEqual(months, original)
        self.assertEqual(members, {"ZZ", "ZZ-NEW"})

    def test_rectangular_even_when_every_factor_is_unknown(self):
        months = {start: {"AA": pair(index, "AA", None)} for index, start in enumerate(STARTS)}
        result = panel(STARTS, months, {"AA", "BB"})
        self.assertEqual(result, {"AA": [None] * WINDOW, "BB": [OUTSIDE] * WINDOW})
        self.assertEqual(_counts(result), {
            "members": 2,
            "always_inside": 1,
            "complete_rows": 0,
            "rows_lost_if_complete": 2,
            "known_cells": 0,
            "inside_unknown_cells": 60,
            "outside_cells": 60,
            "cells": 120,
        })

    def test_all_known_constant_rows_include_real_zero(self):
        months = {start: {"AA": pair(index, "AA", 1)} for index, start in enumerate(STARTS)}
        result = panel(STARTS, months, frozenset({"AA"}))
        self.assertEqual(result, {"AA": [0] * WINDOW})
        self.assertEqual(_counts(result)["complete_rows"], 1)

    def test_order_independent_of_mapping_insertion_order(self):
        months = empty_months()
        months[STARTS[1]] = {"BB": pair(1, "BB", 1), "AA": pair(1, "AA", 1.25)}
        original = panel(STARTS, months, {"AA", "BB"})
        months[STARTS[1]] = dict(reversed(list(months[STARTS[1]].items())))
        self.assertEqual(panel(tuple(STARTS), dict(reversed(list(months.items()))), {"AA", "BB"}), original)

    def test_rejects_wrong_length_duplicate_month_or_skipped_start(self):
        for starts in (STARTS[1:], [STARTS[0], *STARTS[:-1]], STARTS[:-1] + [CALENDAR[60]]):
            with self.subTest(length=len(starts), last=starts[-1]):
                with self.assertRaisesRegex(ValueError, "60 дат|последовательные месяцы"):
                    panel(starts, empty_months(), {"AA"})

    def test_rejects_missing_or_future_month(self):
        months = empty_months()
        for invalid in (
            {start: rows for start, rows in months.items() if start != STARTS[7]},
            {**months, CALENDAR[60]: {}},
        ):
            with self.subTest(size=len(invalid)):
                with self.assertRaisesRegex(ValueError, "совпадать с starts"):
                    panel(STARTS, invalid, {"AA"})

    def test_rejects_mismatched_label_or_date(self):
        for change in (
            {"ticker": "OTHER"}, {"start": STARTS[2]}, {"end": STARTS[3]},
        ):
            months = empty_months()
            months[STARTS[1]]["AA"] = {**pair(1, "AA", 1), **change}
            with self.subTest(change=change):
                with self.assertRaisesRegex(ValueError, "ключ или дата"):
                    panel(STARTS, months, {"AA"})
        months = empty_months()
        months[STARTS[-1]]["AA"] = {**pair(WINDOW - 1, "AA", 1), "end": CALENDAR[61]}
        with self.assertRaisesRegex(ValueError, "следующем месяце"):
            panel(STARTS, months, {"AA"})

    def test_distinguishes_missing_key_from_explicit_none(self):
        months = empty_months()
        record = pair(0, "AA", None)
        del record["factor"]
        months[STARTS[0]]["AA"] = record
        with self.assertRaisesRegex(ValueError, "отсутствует ключ factor"):
            panel(STARTS, months, {"AA"})

    def test_rejects_nonnumeric_nonpositive_and_nonfinite_factor(self):
        for factor in (True, "1", 0, -0.5, float("inf"), float("nan")):
            months = empty_months()
            months[STARTS[0]]["AA"] = pair(0, "AA", factor)
            with self.subTest(factor=factor):
                with self.assertRaisesRegex(ValueError, "factor должен быть"):
                    panel(STARTS, months, {"AA"})

    def test_arbitrary_import_name(self):
        spec = spec_from_file_location("integration_sol_1", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        self.assertEqual(api.panel(STARTS, empty_months(), {"AA"}), {"AA": [OUTSIDE] * WINDOW})


class StreamingTest(unittest.TestCase):
    def setUp(self):
        self.signals = CALENDAR[61:]
        self.snapshots = [(day, [{"day": day, "ticker": "AA"}], ()) for day in self.signals]

    @staticmethod
    def blocks(limit):
        for index in range(limit):
            yield CALENDAR[index], CALENDAR[index + 1], [pair(index, "AA", index + 1)], ()

    def test_one_new_block_only_after_each_signal(self):
        read = []

        def observed():
            for block in self.blocks(WINDOW + 1):
                read.append(block[0])
                yield block

        frames = decision_panels(CALENDAR, self.signals, observed(), self.snapshots)
        first = next(frames)
        self.assertEqual(read, STARTS)
        self.assertEqual(first[:3], (self.signals[0], STARTS, CALENDAR[60]))
        self.assertEqual(first[3], {"AA": list(range(WINDOW))})
        second = next(frames)
        self.assertEqual(read, CALENDAR[:61])
        self.assertEqual(second[3], {"AA": list(range(1, WINDOW + 1))})
        with self.assertRaises(StopIteration):
            next(frames)

    def test_first_history_unchanged_with_future_blocks_removed(self):
        first_full = next(decision_panels(CALENDAR, self.signals, self.blocks(61), self.snapshots))

        def prefix():
            yield from self.blocks(60)
            raise AssertionError("решение прочитало будущий блок")

        early = list(decision_panels(CALENDAR[:62], self.signals[:1], prefix(), self.snapshots[:1]))
        self.assertEqual(early, [first_full])

    def test_duplicate_row_stops_before_emitting_panel(self):
        blocks = list(self.blocks(60))
        old = blocks[0]
        blocks[0] = old[0], old[1], old[2] * 2, old[3]
        frames = decision_panels(CALENDAR, self.signals[:1], blocks, self.snapshots[:1])
        with self.assertRaisesRegex(ValueError, "повтор"):
            next(frames)

    def test_rejects_wrong_calendar_pair(self):
        blocks = list(self.blocks(60))
        start, _, rows, events = blocks[-1]
        blocks[-1] = start, self.signals[0], rows, events
        frames = decision_panels(CALENDAR, self.signals[:1], blocks, self.snapshots[:1])
        with self.assertRaisesRegex(ValueError, "пара месячных дат"):
            next(frames)

    def test_unknown_row_can_be_present_at_exit_and_return(self):
        self.assertEqual(_return_indices([None, None, OUTSIDE, OUTSIDE, None, 0.0]), (1, 2, 4))
        self.assertIsNone(_return_indices([OUTSIDE, OUTSIDE, None, None]))


if __name__ == "__main__":
    unittest.main()
