"""Авторские проверки владения, версий, единицы и порядка действий"""

import unittest
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from api import UNKNOWN, rights


OLD = "2020-01-31"
NEW = "2020-02-28"
DAY = "2020-03-02"
ENTRY = "2020-02-03"
SID = "CUSIP.ZZ0000001"
SYMBOL = "ZZ-ISSUE"
QUOTE = "conditional_nominal_vendor_close"
SESSIONS = [
    f"2020-02-{d:02d}" for d in (3, 4, 5, 6, 7, 10, 11, 12, 13, 14, 18, 19, 20, 21, 24, 25, 26, 27, 28)
] + [DAY]


def nominal(d, *, anchor=OLD, kind="path", factor=1, **fields):
    return dict(dict(anchor=anchor, security_id=SID, date=d, kind=kind, price=17,
                     quote=QUOTE, factor=factor, basis_failure=False, cash_failure=False), **fields)


def anchored(d, *, anchor=OLD, source="base", kind="dividends",
             status="cash_amount_and_payable_supported", amount="2", due="2020-03-12", **fields):
    base = dict(source=source, day=d, date=d, signal_date=anchor, source_symbol=SYMBOL,
                security_id=SID, event_type=kind, event_status=status, cash_usd=amount, payable_on=due,
                split_ratio="1", basis_failure=False, cash_failure=False)
    return dict(base, **fields)


def overlay(d, *, pay="2020-03-12", amount="2", **fields):
    return dict(dict(source="overlay", day=d, date=d, security_id=SID, symbol=SYMBOL,
                     pay_date=pay, amount_usd=amount), **fields)


def split(d, ratio="3/2"):
    return dict(source="split", day=d, event_date=d, source_symbol=SYMBOL,
                event_type="splits", amount_or_ratio=ratio)


def bridge(*inside, **fields):
    return [nominal(ENTRY, kind="entry"), nominal(ENTRY), *inside, nominal(DAY, **fields)]


class RightsTests(unittest.TestCase):
    def test_api_loads_under_arbitrary_name(self):
        spec = spec_from_file_location("r128_independent", Path(__file__).with_name("api.py"))
        api = module_from_spec(spec)
        spec.loader.exec_module(api)
        result = api.rights(OLD, NEW, SID, DAY, [], [])
        self.assertEqual((result["basis"], result["reason"], result["events"]), (UNKNOWN, "NO_OLD_ENTRY", []))

    def test_first_purchase_excluded_and_shared_event_paid_once_in_the_register(self):
        rows = [*bridge(), nominal(DAY, anchor=NEW, kind="entry"), nominal(DAY, anchor=NEW)]
        first = anchored(ENTRY, amount="40")
        shared = anchored(DAY)
        paired = dict(shared, signal_date=NEW)
        corrected = anchored(DAY, source="correction", amount="7/2")
        actions = [first, shared, paired, corrected]
        initial = deepcopy((rows, actions))
        result = rights(OLD, NEW, SID, DAY, rows, actions)
        no_right, right = result["events"]
        self.assertEqual((no_right["amount_usd"], no_right["ownership"]), (None, "ENTRY_EXCLUDED"))
        self.assertEqual((right["amount_usd"], right["occurrence"], right["payable_on"]),
                         (Fraction(7, 2), "SAME_EVENT", "2020-03-12"))
        self.assertEqual(len(result["carried"]), 1)
        self.assertEqual((right["receipt"], result["spendable"]), (UNKNOWN, UNKNOWN))
        self.assertEqual(len(right["versions"]), 3)
        self.assertEqual((rows, actions), initial)

    def test_same_amount_at_two_anchors_does_not_establish_identity(self):
        rows = [*bridge(), nominal(DAY, anchor=NEW, kind="entry"), nominal(DAY, anchor=NEW)]
        one, = rights(OLD, NEW, SID, DAY, rows,
                      [anchored(DAY), anchored(DAY, anchor=NEW, source_symbol="ZZ-OTHER")])["events"]
        self.assertEqual((one["amount_usd"], one["occurrence"], one["reason"]),
                         (None, "CONFLICT", "ANCHOR_EVENT_CONFLICT"))

    def test_new_only_is_not_a_proved_old_right(self):
        rows = [*bridge(), nominal(DAY, anchor=NEW, kind="entry"), nominal(DAY, anchor=NEW)]
        one, = rights(OLD, NEW, SID, DAY, rows, [anchored(DAY, anchor=NEW)])["events"]
        self.assertEqual((one["amount_usd"], one["occurrence"], one["reason"]),
                         (None, "NEW_ONLY", "UNPROVED_DIVIDEND_LINK"))

    def test_independent_conflicting_due_date_does_not_cancel_known_amount(self):
        d = "2020-02-19"
        rows = bridge(nominal(d))
        event, = rights(OLD, NEW, SID, DAY, rows,
                        [anchored(d), overlay(d, pay="2020-03-16")])["events"]
        self.assertEqual((event["amount_usd"], event["payable_on"], event["reason"]),
                         (Fraction(2), None, "CONFLICTING_CASH_TERMS"))
        wrong = rights(OLD, NEW, SID, DAY, rows,
                       [anchored(d, status="unresolved_cash_amount_or_payment", amount="0"),
                        overlay(d, symbol="ZZ-OTHER")])["events"][0]
        self.assertEqual((wrong["amount_usd"], wrong["link_issue"]), (None, "OVERLAY_SYMBOL_MISMATCH"))

    def test_missing_symbol_only_blocks_its_own_event(self):
        d, other = "2020-02-19", "2020-02-20"
        result = rights(OLD, NEW, SID, DAY, bridge(nominal(d), nominal(other)),
                        [anchored(d, source_symbol=None), anchored(other)])
        self.assertEqual((result["events"][0]["amount_usd"], result["events"][1]["amount_usd"]),
                         (None, Fraction(2)))

    def test_overlay_repairs_only_linked_cash_terms_and_expired_plan_is_unverified(self):
        d = "2020-02-19"
        rows = bridge(nominal(d, cash_failure=True))
        actions = [anchored(d, status="unresolved_cash_amount_or_payment", amount="0", due=None),
                   overlay(d, pay="2020-02-25", amount="3/4")]
        result = rights(OLD, NEW, SID, DAY, rows, actions)
        event, = result["events"]
        self.assertEqual((event["amount_usd"], event["payable_status"], event["receipt"]),
                         (Fraction(3, 4), "PLAN_DUE_UNVERIFIED", UNKNOWN))
        self.assertEqual(result["cash_terms_repaired"], [d])
        self.assertEqual(result["spendable"], UNKNOWN)

    def test_split_at_entry_does_not_multiply_one_post_entry_share(self):
        later = "2020-02-20"
        initial = anchored(ENTRY, kind="splits", status="quantity_split_with_document",
                           split_ratio="2", amount=None, due=None)
        rows = [nominal(ENTRY, kind="entry"), nominal(ENTRY, factor=2),
                nominal(later, factor=2), nominal(DAY, factor=2)]
        result = rights(OLD, NEW, SID, DAY, rows, [initial, anchored(later)])
        self.assertEqual(result["old_quantity"], Fraction(1))
        self.assertEqual(result["events"][1]["amount_usd"], Fraction(2))

    def test_certified_later_split_repairs_quantity_without_price(self):
        d, cash = "2020-02-19", "2020-02-20"
        before = anchored(d, kind="splits", status="unresolved_basis_distribution_or_multiple_actions",
                          amount=None, due=None)
        rows = bridge(nominal(d, basis_failure=True, price=None), nominal(cash, price=None), price=None)
        result = rights(OLD, NEW, SID, DAY, rows, [before, split(d), anchored(cash)])
        self.assertEqual((result["basis"], result["old_quantity"], result["basis_flag_repaired"]),
                         ("OK", Fraction(3, 2), [d]))
        self.assertEqual((result["events"][1]["amount_usd"], result["events"][1]["receipt"]),
                         (Fraction(3), UNKNOWN))
        wrong = dict(before, security_id="CUSIP.ZZ0000002")
        ambiguous = rights(OLD, NEW, SID, DAY, rows, [before, wrong, split(d), anchored(cash)])
        self.assertEqual((ambiguous["basis"], ambiguous["old_quantity"]), (UNKNOWN, None))
        self.assertEqual(ambiguous["events"][0]["reason"], "AMBIGUOUS_SPLIT_SYMBOL")
        self.assertEqual(ambiguous["events"][1]["amount_usd"], None)

    def test_same_day_dividend_and_split_keep_unknown_amount_and_known_plan(self):
        d = "2020-02-19"
        rows = bridge(nominal(d, basis_failure=True))
        actions = [anchored(d), anchored(d, kind="splits", status="unresolved_basis_distribution_or_multiple_actions",
                                         amount=None, due=None), split(d)]
        result = rights(OLD, NEW, SID, DAY, rows, actions)
        money, shares = result["events"]
        self.assertEqual((money["amount_usd"], money["payable_on"], money["reason"]),
                         (None, "2020-03-12", "SAME_DAY_ORDER_UNKNOWN"))
        self.assertEqual((shares["share_ratio"], result["old_quantity"]), (Fraction(3, 2), Fraction(3, 2)))
        self.assertEqual(result["pending_claims"][0]["amount_usd"], None)

    def test_distribution_is_a_separate_share_entitlement(self):
        d = "2020-02-19"
        distribution = dict(source="distribution", day=d, effective_date=d, security_id=SID,
                            successor_distribution_ratio="1/4", new_security="ZZ-CHILD")
        result = rights(OLD, NEW, SID, DAY, bridge(nominal(d)), [distribution])
        event, = result["events"]
        self.assertEqual((result["old_quantity"], event["kind"], event["stock_entitlement"], event["amount_usd"]),
                         (Fraction(1), "distribution", Fraction(1, 4), None))
        self.assertEqual((event["stock_successor"], event["receipt"]), ("ZZ-CHILD", UNKNOWN))

    def test_missing_right_path_preserves_earlier_right_and_outside_date_is_hidden(self):
        d = "2020-02-19"
        action = anchored(d, status="payment_outside_development", due=None, amount="3/2")
        rows = [nominal(ENTRY, kind="entry"), nominal(ENTRY), nominal(d)]
        result = rights(OLD, NEW, SID, DAY, rows, [action])
        event, = result["events"]
        self.assertEqual((result["basis"], result["old_quantity"]), (UNKNOWN, None))
        self.assertEqual((event["amount_usd"], event["payable_on"], event["payable_status"]),
                         (Fraction(3, 2), None, "AFTER_WINDOW"))
        self.assertEqual(result["carried"], [(d, "dividend")])

    def test_expected_gap_on_february_fourth_blocks_the_march_right(self):
        gap = "2020-02-04"
        rows = [nominal(ENTRY, kind="entry"), *(nominal(d) for d in SESSIONS if d != gap)]
        result = rights(OLD, NEW, SID, DAY, rows, [anchored(DAY)], expected_days=SESSIONS)
        event, = result["events"]
        self.assertEqual((result["basis"], result["first_basis_gap"], result["old_quantity"]),
                         (UNKNOWN, gap, None))
        self.assertEqual((event["amount_usd"], event["payable_on"], event["reason"]),
                         (None, "2020-03-12", "UNKNOWN_ENTITLED_QUANTITY"))
        legacy = rights(OLD, NEW, SID, DAY, rows, [anchored(DAY)])
        self.assertEqual((legacy["basis"], legacy["events"][0]["amount_usd"]), ("OK", Fraction(2)))

    def test_gap_preserves_earlier_right_and_blocks_rights_on_and_after_gap(self):
        before, gap = "2020-02-04", "2020-02-05"
        rows = [nominal(ENTRY, kind="entry"), *(nominal(d) for d in SESSIONS if d != gap)]
        actions = [anchored(d) for d in (before, gap, DAY)]
        result = rights(OLD, NEW, SID, DAY, rows, actions, expected_days=SESSIONS)
        self.assertEqual([e["amount_usd"] for e in result["events"]], [Fraction(2), None, None])
        self.assertEqual(result["first_basis_gap"], gap)
        self.assertEqual(result["carried"], [(before, "dividend")])
        self.assertEqual([e["payable_on"] for e in result["pending_claims"]], ["2020-03-12"] * 3)

    def test_existing_path_with_unknown_cash_flag_preserves_units_and_price(self):
        uncertain = "2020-02-04"
        rows = [nominal(ENTRY, kind="entry"),
                *(nominal(d, cash_failure=None) if d == uncertain else nominal(d) for d in SESSIONS)]
        saved = deepcopy(rows)
        result = rights(OLD, NEW, SID, DAY, rows, [], expected_days=SESSIONS)
        self.assertEqual((result["basis"], result["old_quantity"]), ("OK", Fraction(1)))
        self.assertEqual((result["cash_terms_unresolved"], result["reason"]),
                         ([uncertain], "CASH_TERMS_UNRESOLVED"))
        self.assertEqual(result["events"], [])
        self.assertEqual(rows, saved)

    def test_rejects_repeated_primary_key_and_actions_after_boundary(self):
        rows = bridge()
        same = anchored(DAY)
        with self.assertRaisesRegex(ValueError, "DUPLICATE_PRIMARY_KEY"):
            rights(OLD, NEW, SID, DAY, rows, [same, same])
        with self.assertRaisesRegex(ValueError, "OUTSIDE_REQUEST"):
            rights(OLD, NEW, SID, DAY, rows, [anchored("2020-03-03")])
        with self.assertRaisesRegex(ValueError, "DUPLICATE_OBSERVATION"):
            rights(OLD, NEW, SID, DAY, [*rows, rows[-1]], [])
        with self.assertRaisesRegex(ValueError, "INVALID_MONTH_PAIR"):
            rights(OLD, "2020-04-30", SID, "2020-05-01", [], [])
