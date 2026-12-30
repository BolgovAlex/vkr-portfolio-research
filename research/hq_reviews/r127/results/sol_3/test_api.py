"""Авторские проверки разделения котировки, базы и денег"""

import math
import unittest
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import BASIS_EVENT, CASH_EVENT, QUOTE, SPLIT_EVENT, UNKNOWN, units


ANCHOR = "2020-03-31"
KEY = "CUSIP.ZZ0000001"
DAYS = ["2020-04-01", "2020-04-02", "2020-04-03", "2020-04-06"]


def entry(day=DAYS[0], **fields):
    return dict(dict(anchor=ANCHOR, security_id=KEY, date=day, kind="entry", price=12,
                     quote=QUOTE, event="no_recorded_event"), **fields)


def path(day, **fields):
    return dict(dict(anchor=ANCHOR, security_id=KEY, date=day, kind="path", price=12,
                     quote=QUOTE, factor=1, basis_failure=False, cash_failure=False), **fields)


class UnitsTests(unittest.TestCase):
    def test_api_imports_under_arbitrary_name(self):
        spec = spec_from_file_location("r127_independent", Path(__file__).with_name("api.py"))
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        row = module.units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0])])[DAYS[0]]
        self.assertEqual((row["factor"], row["basis"], row["cash_issue"]), (1, "OK", False))

    def test_nomination_and_first_path_are_one_quote_and_only_one_event(self):
        rows = [entry(event="cash_amount_and_payable_supported"), *(path(d) for d in DAYS)]
        before = deepcopy(rows)
        result = units(ANCHOR, KEY, DAYS, rows)
        self.assertEqual(result[DAYS[0]]["valuation"], 12)
        self.assertEqual(result[DAYS[0]]["event"], "cash_amount_and_payable_supported")
        self.assertTrue(all(result[d]["event"] is None for d in DAYS[1:]))
        self.assertTrue(all(row["spendable"] == row["trading"] == UNKNOWN for row in result.values()))
        self.assertEqual(rows, before)

    def test_cash_obstacle_persists_without_cancelling_the_quote(self):
        rows = [entry(), path(DAYS[0]), path(DAYS[1], cash_failure=True), path(DAYS[2]), path(DAYS[3])]
        states = units(ANCHOR, KEY, DAYS, rows)
        self.assertEqual([row["cash_issue"] for row in states.values()], [False, True, True, True])
        self.assertTrue(all(row["basis"] == "OK" and row["valuation"] == 12 for row in states.values()))
        self.assertEqual(states[DAYS[3]]["cash_reason"], "PATH_CASH_FAILURE")
        self.assertEqual(states[DAYS[3]]["spendable"], UNKNOWN)

    def test_entry_cash_status_does_not_invent_an_entitlement_or_remove_valuation(self):
        rows = [entry(event=CASH_EVENT), path(DAYS[0]), path(DAYS[1])]
        states = units(ANCHOR, KEY, DAYS[:2], rows)
        self.assertEqual([row["cash_issue"] for row in states.values()], [True, True])
        self.assertEqual(states[DAYS[1]]["valuation"], 12)
        self.assertIsNone(states[DAYS[1]]["event"])
        self.assertNotIn("cash_amount", states[DAYS[0]])

    def test_documented_split_and_a_later_unresolved_transfer(self):
        rows = [entry(event=SPLIT_EVENT), path(DAYS[0], factor=2), path(DAYS[1], factor=2),
                path(DAYS[2], factor=3, basis_failure=True), path(DAYS[3], factor=3)]
        states = units(ANCHOR, KEY, DAYS, rows)
        one, two, three, four = states.values()
        self.assertEqual((one["factor"], one["unit_change"], one["valuation"]),
                         (2, "DOCUMENTED_SPLIT_AT_ENTRY", 12))
        self.assertIsNone(two["unit_change"])
        unlabelled = units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0], factor=2)])[DAYS[0]]
        self.assertEqual(unlabelled["unit_change"], "ENTRY_FACTOR_CHANGE_WITHOUT_EVENT")
        for row in (three, four):
            self.assertEqual((row["factor"], row["basis"], row["price"], row["valuation"]),
                             (None, UNKNOWN, 12, None))
        bad_entry = units(ANCHOR, KEY, DAYS[:1], [entry(event=BASIS_EVENT), path(DAYS[0])])[DAYS[0]]
        self.assertEqual((bad_entry["basis_reason"], bad_entry["factor"]), ("ENTRY_BASIS_EVENT", None))

    def test_missing_inside_and_right_end_do_not_carry_price_or_clear_cash_evidence(self):
        rows = [entry(), path(DAYS[0]), path(DAYS[2])]
        first, missing, resumed, last = units(ANCHOR, KEY, DAYS, rows).values()
        self.assertEqual((first["cash_issue"], missing["cash_issue"], resumed["cash_issue"]),
                         (False, None, None))
        self.assertEqual((missing["price"], last["price"], last["factor"]), (None, None, None))
        self.assertEqual((resumed["price"], resumed["basis"]), (12, "OK"))
        self.assertEqual(last["price_reason"], "MISSING_PATH")
        self.assertTrue(all(item["cash_issue"] is None for item in units(ANCHOR, KEY, DAYS, []).values()))

    def test_conflicting_entry_quote_is_not_resolved_by_rounding_or_foreign_anchor(self):
        alien = "2020-02-28"
        rows = [entry(), path(DAYS[0], price=12.001),
                path(DAYS[0], anchor=alien, price=12), path(DAYS[1], anchor=alien, factor=9)]
        first, second = units(ANCHOR, KEY, DAYS[:2], rows).values()
        self.assertEqual((first["price"], first["price_reason"]), (None, "ENTRY_PATH_PRICE_CONFLICT"))
        self.assertEqual((second["price"], second["factor"], second["price_reason"]),
                         (None, None, "OTHER_ANCHOR_ONLY"))

    def test_price_validity_and_basis_are_separate(self):
        for number in (0, -1, True, math.inf, math.nan):
            with self.subTest(number=number):
                row = units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0], price=number)])[DAYS[0]]
                self.assertEqual((row["price"], row["factor"], row["basis"]), (None, 1, "OK"))
        row = units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0], factor=None)])[DAYS[0]]
        self.assertEqual((row["valuation"], row["factor"], row["price"]), (None, None, 12))

    def test_rejects_late_rows_bad_order_and_duplicate_keys(self):
        with self.assertRaisesRegex(ValueError, "INVALID_FRAME_OR_KIND"):
            units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[1])])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_OBSERVATION"):
            units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0]), path(DAYS[0])])
        with self.assertRaisesRegex(ValueError, "ENTRY_NOT_FIRST_SESSION"):
            units(ANCHOR, KEY, DAYS, [entry(DAYS[1])])
        with self.assertRaisesRegex(ValueError, "EXPECTED_INCREASING"):
            units(ANCHOR, KEY, list(reversed(DAYS)), [])
        with self.assertRaisesRegex(ValueError, "EXPECTED_BOOL_OR_NONE"):
            units(ANCHOR, KEY, DAYS[:1], [entry(), path(DAYS[0], basis_failure=0)])
