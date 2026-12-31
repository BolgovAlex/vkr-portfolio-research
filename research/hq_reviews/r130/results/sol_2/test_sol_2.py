"""Авторские пробы R130 на вымышленных выпусках"""

import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r130.results.sol_2 import query, study
from r130.results.sol_2.api import budget, capital_limit, prepare_prices
from r130.results.sol_2.run import continuity


START = "2021-10-29"
FIRST = "2021-11-01"
END = "2021-11-30"
EDGE = "2021-12-01"
LATE = "2021-12-02"
LAST = study.feed.END
ROOT = Path("unused")
F = Fraction


def signal(day=START, names=("TEST_A", "TEST_B", "TEST_C", "TEST_D")):
    return {"day": day, "members": {
        name: {"cusip": f"unit_{name}", "permno": None, "values": dict.fromkeys(study.feed.FIELDS, 1)}
        for name in names
    }}


def nominal(name, anchor, day, price, kind="path"):
    return {
        "security_id": f"unit_{name}", "anchor": anchor, "date": day, "kind": kind, "price": price,
        "quote": study.QUOTE, "event": "no_recorded_event", "factor": 1, "basis_failure": False,
    }


def frame(start=START, end=END, span=None, rows=()):
    return {"start": start, "day": end, "span": [START, FIRST, END] if span is None else span,
            "nominal": list(rows), "actions": []}


class BudgetTest(unittest.TestCase):
    def setUp(self):
        self.signal = signal()
        self.weights = {"TEST_A": "0.3", "TEST_B": F(1, 4), "TEST_C": F(1, 10), "TEST_D": 0}
        self.frame = frame(rows=[
            nominal("TEST_A", START, FIRST, "8", "entry"),
            nominal("TEST_C", START, FIRST, 11, "entry"),
            nominal("TEST_B", START, END, 2, "path"),
        ])

    def test_exact_budget_arbitrary_weights(self):
        before = deepcopy((self.signal, self.weights, self.frame))
        result = budget(self.signal, self.weights, self.frame, 100)
        self.assertEqual(result, {
            "cash": F(7, 20), "unpriced": F(1, 4), "rounding": F(4, 25), "whole": F(6, 25),
            "quantities": {"TEST_A": 3, "TEST_B": None, "TEST_C": 0, "TEST_D": 0},
        })
        parts = [result[key] for key in ("cash", "unpriced", "rounding", "whole")]
        self.assertTrue(all(type(part) is F for part in parts))
        self.assertEqual(sum(parts), 1)
        self.assertEqual((self.signal, self.weights, self.frame), before)

    def test_empty_and_zero_weight(self):
        for inputs, weights, quantities in (
            (signal(names=()), {}, {}),
            (signal(names=("TEST_A",)), {"TEST_A": 0}, {"TEST_A": 0}),
        ):
            with self.subTest(weights=weights):
                self.assertEqual(budget(inputs, weights, frame(), 10),
                                 dict(cash=F(1), unpriced=F(0), rounding=F(0), whole=F(0), quantities=quantities))

    def test_wrong_weights_or_capital(self):
        bad_weights = ({}, self.weights | {"TEST_D": -1}, self.weights | {"TEST_D": 1},
                       self.weights | {"TEST_D": "NaN"}, self.weights | {"TEST_Z": 0})
        for weights in bad_weights:
            with self.subTest(weights=weights), self.assertRaises(ValueError):
                budget(self.signal, weights, self.frame, 100)
        for capital in (0, -1, "inf", None, True):
            with self.subTest(capital=capital), self.assertRaises(ValueError):
                budget(self.signal, self.weights, self.frame, capital)

    def test_hypothetical_first_or_last_session_and_duplicate(self):
        broken = (
            self.frame | {"span": [START, "2021-11-02", END]},
            self.frame | {"day": LAST, "span": [START, FIRST, LAST]},
            self.frame | {"start": "2021-10-28"},
            self.frame | {"nominal": self.frame["nominal"] + [self.frame["nominal"][0]]},
        )
        for candidate in broken:
            with self.subTest(case=candidate), self.assertRaises(ValueError):
                budget(self.signal, self.weights, candidate, 100)

    def test_threshold_uses_only_positive_weights_and_is_exact_at_equality(self):
        updated = self.frame | {"nominal": self.frame["nominal"] + [
            nominal("TEST_B", START, FIRST, 5, "entry"),
        ]}
        limit = capital_limit(*prepare_prices(self.signal, self.weights, updated))
        self.assertEqual(limit, {"status": "EXACT", "minimum": F(110), "lower_bound": F(110)})
        self.assertEqual(budget(self.signal, self.weights, updated, F(110) - F(1, 100))["quantities"]["TEST_C"], 0)
        self.assertEqual(budget(self.signal, self.weights, updated, 110)["quantities"]["TEST_C"], 1)

    def test_threshold_with_one_price_missing_or_no_prices(self):
        limited = capital_limit(*prepare_prices(self.signal, self.weights, self.frame))
        self.assertEqual(limited, {"status": "LOWER_BOUND", "minimum": None, "lower_bound": F(110)})
        none = capital_limit(*prepare_prices(self.signal, self.weights, frame()))
        self.assertEqual(none, {"status": "UNKNOWN", "minimum": None, "lower_bound": None})
        empty = capital_limit(*prepare_prices(signal(names=()), {}, frame()))
        self.assertEqual(empty, {"status": "EMPTY", "minimum": None, "lower_bound": None})

    def test_dated_key_required_and_ambiguity_is_not_resolved_by_label(self):
        tampered = deepcopy(self.signal)
        tampered["members"]["TEST_B"]["cusip"] = tampered["members"]["TEST_A"]["cusip"]
        result = budget(tampered, self.weights, self.frame, 100)
        self.assertEqual(result["unpriced"], F(11, 20))
        self.assertEqual(result["quantities"]["TEST_A"], None)


class HoldTest(unittest.TestCase):
    @staticmethod
    def old(price=10):
        return [nominal("TEST_A", START, FIRST, 8, "entry"),
                nominal("TEST_A", START, FIRST, 8), nominal("TEST_A", START, END, 9),
                nominal("TEST_A", START, EDGE, price)]

    def test_gap_is_found_before_carry_even_with_observed_edge(self):
        rows = [row for row in self.old() if row["date"] != END]
        with patch.object(study, "carry", side_effect=AssertionError("Календарь проверяется первым")):
            r = study.holding_evidence(START, END, "unit_TEST_A", [FIRST, END, EDGE], rows, [], [])
        self.assertEqual((r["reason"], r["old_price"], r["old_holder_multiplier"], r["quantity_ok"]),
                         ("OLD_CALENDAR_GAP", F(10), None, None))

    def test_comparable_unit_can_have_different_prices(self):
        new = [nominal("TEST_A", END, EDGE, 11, "entry"), nominal("TEST_A", END, EDGE, 11)]
        r = study.holding_evidence(START, END, "unit_TEST_A", [FIRST, END, EDGE], self.old(), new, [])
        self.assertEqual((r["quantity_ok"], r["value_ok"], r["reason"]), (True, False, "PRICE_CONFLICT"))
        self.assertEqual((r["old_price"], r["new_price"], r["old_holder_multiplier"]), (F(10), F(11), F(1)))

    def test_no_new_assignment_preserves_old_quantity_and_price(self):
        inputs = ([FIRST, END, EDGE], {"unit_TEST_A": self.old()}, {}, [])
        next_decision = study.freeze(signal(END, names=("TEST_B",)))
        r = study.holding_rows(study.freeze(signal()), next_decision, "V16",
                               {"TEST_A": 7}, START, END, inputs, "OK", {})["TEST_A"]
        self.assertEqual((r["state"], r["old_quantity"], r["old_price"]), ("KEEP_OLD_IF_HELD", 7, F(10)))
        self.assertEqual((r["next_match"], r["new_entry"], r["delivery"]), ("NO_DATED_CUSIP", False, "UNKNOWN"))
        self.assertIsNone(r["value_ok"])

    def test_last_cut_retains_local_quantity_without_next_session(self):
        old = [nominal("TEST_A", END, EDGE, 8, "entry"),
               nominal("TEST_A", END, EDGE, 8), nominal("TEST_A", END, LAST, 9)]
        inputs = ([EDGE, LAST], {"unit_TEST_A": old}, {}, [])
        r = study.holding_rows(study.freeze(signal(END)), None, "C16", {"TEST_A": 4},
                               END, LAST, inputs, "RIGHT_CENSORED", {})["TEST_A"]
        self.assertEqual((r["reason"], r["next_match"]), ("RIGHT_CENSORED", "RIGHT_CENSORED"))
        self.assertEqual((r["old_quantity"], r["old_price"]), (4, F(9)))
        self.assertIsNone(r["new_entry"])

    def test_later_payload_is_ignored_when_building_shared_session(self):
        days = [START, FIRST, END, EDGE, LATE, LAST]
        index = (days, {day: number for number, day in enumerate(days)})
        current = frame(rows=self.old()[:-1])
        following = frame(END, LAST, days[2:], [
            self.old()[-1], nominal("TEST_A", END, EDGE, 10, "entry"),
        ])
        evidence = study.holding_input(START, END, current, following, index)
        following["nominal"].append({"date": LATE})
        following["actions"].append({"day": LATE})
        self.assertEqual(study.holding_input(START, END, current, following, index), evidence)


class QueryAndCoverageTest(unittest.TestCase):
    def test_default_uses_only_one_signal_and_never_opens_accounts(self):
        with patch.object(study.feed, "signals", return_value=iter([signal()])) as signals, patch.object(
            study.feed, "accounts", side_effect=AssertionError("Нельзя читать учет на сигнале"),
        ):
            result = query.display(query.request(ROOT, START))
        signals.assert_called_once_with(ROOT, first=START, through=START)
        self.assertEqual(result["scope"], "SIGNAL")
        self.assertEqual(result["modes"]["V16"]["count"], 4)
        self.assertNotIn("after", result["modes"]["V16"])

    def test_after_freezes_both_signals_before_access_and_stays_in_two_frames(self):
        seen = []

        def signals(root, *, first, through):
            seen.append(("signal", root, first, through))
            yield signal(first)

        def accounts(root, *, first, through):
            seen.append(("accounts", root, first, through))
            days, indices = study.calendar(LAST)
            for start, end in ((START, END), (END, LAST)):
                span = days[indices[start]:indices[end] + 1]
                row = nominal("TEST_A", start, span[1], 12000, "entry")
                yield frame(start, end, span, [row])

        with patch.object(study.feed, "signals", signals), patch.object(study.feed, "accounts", accounts):
            result = query.display(query.request(ROOT, START, after=True))
        self.assertEqual(seen, [("signal", ROOT, START, START), ("signal", ROOT, END, END),
                                ("accounts", ROOT, END, LAST)])
        after = result["modes"]["V16"]["after"]
        self.assertEqual([after["budgets"][amount]["quantities"]["TEST_A"] for amount in study.CAPITALS], [0, 0, 8])
        self.assertEqual(after["price_reasons"]["TEST_A"], "OK")
        self.assertEqual(result["right_edge"]["entry"], FIRST)

    def test_missing_dated_block_does_not_consume_the_following_date(self):
        days = (START, END, LAST)

        def reader(root, *, first, through):
            yield {"day": START}
            yield {"day": LAST}

        self.assertEqual(list(study.dated(ROOT, reader, days)),
                         [(START, {"day": START}), (END, None), (LAST, {"day": LAST})])

    def test_first_break_longest_and_complete_year_use_right_edges(self):
        free = [{"day": START, "end": END, "ready": True}, {"day": END, "end": LAST, "ready": False}]
        year = [{"day": f"SIGNAL{month}", "end": f"2020-{month:02}-28", "ready": True}
                for month in range(1, 13)]
        r = continuity(free + year, "ready")
        self.assertEqual(r["first_ready"]["day"], START)
        self.assertEqual(r["first_break_after_ready"]["day"], END)
        self.assertEqual((r["longest"]["months"], r["twelve_month_years"], r["denominator"]), (12, ["2020"], 14))


if __name__ == "__main__":
    unittest.main()
