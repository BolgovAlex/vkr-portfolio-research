import copy
import importlib.util
import unittest
from pathlib import Path
from unittest.mock import patch

from api import DOCUMENTED_SPLIT, QUOTE, carry
from study import Chains, _at_boundary, evaluate


OLD = "2020-01-31"
NEW = "2020-02-28"
FIRST = "2020-02-03"
MIDDLE = "2020-02-14"
DAY = "2020-03-02"
AFTER = "2020-03-03"
CLOSE = "2020-03-31"
ISSUE = "TEST"
EXPECTED = [FIRST, MIDDLE, NEW, DAY]


def nominal(anchor, current, *, kind="path", price: int | float = 100, factor=1, **fields) -> dict:
    return dict(
        dict(anchor=anchor, security_id=ISSUE, date=current, kind=kind, price=price, quote=QUOTE, factor=factor,
             basis_failure=False, cash_failure=False, event="no_recorded_event" if kind == "entry" else None),
        **fields,
    )


def old_path(*, terminal=100) -> list[dict]:
    return [
        nominal(OLD, FIRST, kind="entry"), nominal(OLD, FIRST), nominal(OLD, MIDDLE),
        nominal(OLD, NEW), nominal(OLD, DAY, price=terminal),
    ]


def new_path(*, price: int | float = 100, factor=1, event="no_recorded_event") -> list[dict]:
    return [nominal(NEW, DAY, kind="entry", price=price, event=event), nominal(NEW, DAY, price=price, factor=factor)]


def split(anchor, current, ratio=2, **fields):
    return dict(
        dict(source="base", day=current, signal_date=anchor, security_id=ISSUE, date=current, source_symbol="SYN",
             event_type="splits", event_status=DOCUMENTED_SPLIT, split_ratio=ratio, basis_failure=False),
        **fields,
    )


class CarryTests(unittest.TestCase):
    def test_equal_and_unequal_in_known_basis_preserve_old_price(self):
        for price, expected in ((100, True), (100.000001, False)):
            with self.subTest(price=price):
                rows = old_path() + new_path(price=price)
                original = copy.deepcopy(rows)
                r = carry(OLD, NEW, ISSUE, DAY, rows, [])
                self.assertIs(r["quantity_ok"], True)
                self.assertIs(r["value_ok"], expected)
                self.assertEqual(r["old_price"], 100)
                self.assertEqual(r["old_price_basis"], "OLD_ANCHOR")
                self.assertEqual(r["new_price_basis"], "OLD_ANCHOR")
                self.assertEqual(r["delivery"], "UNKNOWN")
                self.assertEqual(rows, original)

    def test_documented_split_converts_new_quote_without_double_application(self):
        same = old_path()
        older = [row | {"factor": 2} if row["date"] >= MIDDLE else row for row in same]
        r = carry(OLD, NEW, ISSUE, DAY, older + new_path(price=50), [split(OLD, MIDDLE)])
        self.assertIs(r["quantity_ok"], True)
        self.assertIs(r["value_ok"], True)
        self.assertEqual(r["old_holder_multiplier"], 2)
        self.assertEqual(r["new_units_per_old_anchor_unit"], 2)
        self.assertEqual(r["new_entry_local_price"], 50)
        self.assertEqual(r["new_price"], 100)

        different = carry(OLD, NEW, ISSUE, DAY, older + new_path(price=51), [split(OLD, MIDDLE)])
        self.assertIs(different["quantity_ok"], True)
        self.assertIs(different["value_ok"], False)
        self.assertEqual(different["new_price"] - different["old_price"], 2)

    def test_old_entry_split_is_already_in_the_opening_unit(self):
        older = [row | {"factor": 2} for row in old_path()]
        older[0]["event"] = DOCUMENTED_SPLIT
        r = carry(OLD, NEW, ISSUE, DAY, older + new_path(price=50), [split(OLD, FIRST)])
        self.assertIs(r["value_ok"], True)
        self.assertEqual(r["new_units_per_old_anchor_unit"], 2)
        self.assertEqual(r["old_holder_multiplier"], 1)

    def test_shared_event_has_one_identity_in_two_anchors(self):
        older = old_path()[:-1] + [nominal(OLD, DAY, factor=2)]
        newer = new_path(factor=2, event=DOCUMENTED_SPLIT)
        comment = {"source": "split", "day": DAY, "event_date": DAY, "source_symbol": "SYN",
                   "event_type": "splits", "amount_or_ratio": "2"}
        result = carry(OLD, NEW, ISSUE, DAY, older + newer, [split(OLD, DAY), split(NEW, DAY), comment])
        self.assertIs(result["quantity_ok"], True)
        self.assertIs(result["value_ok"], True)
        self.assertEqual(result["old_holder_multiplier"], 2)
        self.assertEqual(result["new_units_per_old_anchor_unit"], 1)
        incomplete = carry(OLD, NEW, ISSUE, DAY, older + new_path(), [split(OLD, DAY)])
        self.assertIsNone(incomplete["quantity_ok"])
        self.assertEqual(incomplete["reason"], "SHARED_SPLIT_NOT_CONFIRMED")
        self.assertIsNone(incomplete["new_price"])

    def test_ambiguous_symbol_or_conflicting_split_terms_are_local_refusals(self):
        older = [row | {"factor": 2} if row["date"] >= MIDDLE else row for row in old_path()]
        documented = split(OLD, MIDDLE)
        conflict = {"source": "split", "day": MIDDLE, "event_date": MIDDLE, "source_symbol": "SYN",
                    "event_type": "splits", "amount_or_ratio": "3"}
        for actions, expected in (
            ([documented, conflict], "SPLIT_TERMS_CONFLICT"),
            ([documented, split(OLD, MIDDLE, security_id="OTHER")], "AMBIGUOUS_EVENT_SYMBOL"),
        ):
            with self.subTest(expected=expected):
                r = carry(OLD, NEW, ISSUE, DAY, older + new_path(), actions)
                self.assertIsNone(r["quantity_ok"])
                self.assertIsNone(r["value_ok"])
                self.assertEqual(r["reason"], expected)
                self.assertEqual(r["old_price"], 100)

    def test_raw_price_equality_cannot_resolve_missing_basis_or_factor_change(self):
        for changed, expected in (
            ({"factor": 2}, "UNCONFIRMED_FACTOR_CHANGE"),
            ({"basis_failure": None}, "PATH_BASIS_UNKNOWN"),
        ):
            older = old_path()
            older[-1] |= changed
            r = carry(OLD, NEW, ISSUE, DAY, older + new_path(), [])
            self.assertIsNone(r["quantity_ok"])
            self.assertIsNone(r["value_ok"])
            self.assertIsNone(r["new_price"])
            self.assertEqual(r["new_local_price"], 100)
            self.assertEqual(r["reason"], expected)

    def test_unknown_entry_status_and_distribution_never_assign_quantity(self):
        r = carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(event="UNKNOWN"), [])
        self.assertEqual(r["new_quantity_reason"], "ENTRY_BASIS_UNKNOWN")
        event = {"source": "distribution", "day": MIDDLE, "security_id": ISSUE}
        r = carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(), [event])
        self.assertEqual(r["old_quantity_reason"], "EVENT_BASIS_UNKNOWN")
        self.assertIsNone(r["quantity_ok"])
        self.assertIsNone(r["value_ok"])

    def test_price_conflict_or_missing_quote_keeps_independent_quantity(self):
        later = new_path()
        later[0]["price"] = 99
        r = carry(OLD, NEW, ISSUE, DAY, old_path() + later, [])
        self.assertIs(r["quantity_ok"], True)
        self.assertIsNone(r["value_ok"])
        self.assertEqual(r["reason"], "ENTRY_PATH_CONFLICT")
        self.assertEqual(r["old_price"], 100)

        older = old_path()
        older[-1].update(price=None, quote="invalid_or_missing_archive_bar")
        r = carry(OLD, NEW, ISSUE, DAY, older + new_path(price=90), [])
        self.assertIs(r["quantity_ok"], True)
        self.assertIsNone(r["value_ok"])
        self.assertIsNone(r["old_price"])
        self.assertEqual(r["new_price"], 90)

    def test_cash_event_has_no_effect_on_quantity_or_delivery(self):
        cash = split(OLD, MIDDLE, event_type="dividends",
                     event_status="unresolved_cash_amount_or_payment", cash_failure=True)
        r = carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(), [cash])
        self.assertIs(r["quantity_ok"], True)
        self.assertIs(r["value_ok"], True)
        self.assertEqual(r["delivery"], "UNKNOWN")

    def test_missing_right_edge_and_internal_session_preserve_local_information(self):
        missing_right = evaluate(OLD, NEW, ISSUE, EXPECTED, old_path()[:-1], new_path(price=90), [])
        self.assertEqual(missing_right["old_quantity_reason"], "MISSING_PATH")
        self.assertIsNone(missing_right["old_price"])
        self.assertEqual(missing_right["new_price"], 90)
        self.assertEqual(missing_right["new_price_basis"], "NEW_ANCHOR")

        missing_inside = [row for row in old_path() if row["date"] != MIDDLE]
        r = evaluate(OLD, NEW, ISSUE, EXPECTED, missing_inside, new_path(), [])
        self.assertIsNone(r["value_ok"])
        self.assertEqual(r["old_price"], 100)
        self.assertEqual(r["old_quantity_reason"], "MISSING_PATH")

    def test_one_sided_and_final_censoring_never_invent_delivery(self):
        old_only = carry(OLD, NEW, ISSUE, DAY, old_path(), [])
        self.assertEqual(old_only["old_price"], 100)
        self.assertEqual(old_only["old_holder_multiplier"], 1)
        self.assertIsNone(old_only["new_price"])
        self.assertIsNone(old_only["quantity_ok"])
        new_only = carry(OLD, NEW, ISSUE, DAY, new_path(), [])
        self.assertEqual(new_only["new_price_basis"], "NEW_ANCHOR")
        self.assertIsNone(new_only["value_ok"])

        old, first, end = "2021-11-30", "2021-12-01", "2021-12-31"
        nominal_rows = [nominal(old, first, kind="entry"), nominal(old, first), nominal(old, end)]
        censored = carry(old, end, ISSUE, end, nominal_rows, [])
        self.assertEqual(censored["reason"], "RIGHT_CENSORED")
        self.assertEqual(censored["old_price"], 100)
        self.assertIsNone(censored["quantity_ok"])
        self.assertEqual(censored["delivery"], "UNKNOWN")

    def test_bad_key_late_input_and_duplicate_event_raise(self):
        for extra in (nominal(NEW, AFTER), nominal(NEW, DAY), nominal(OLD, MIDDLE, security_id="OTHER")):
            with self.assertRaises(ValueError):
                carry(OLD, NEW, ISSUE, DAY, old_path() + new_path() + [extra], [])
        with self.assertRaisesRegex(ValueError, "вне префикса"):
            carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(), [split(NEW, AFTER)])
        duplicate = split(OLD, MIDDLE)
        with self.assertRaisesRegex(ValueError, "Повтор записи события"):
            carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(), [duplicate, duplicate])

    def test_pure_function_import_by_file(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из API")):
            self.assertIs(api.carry(OLD, NEW, ISSUE, DAY, old_path() + new_path(), [])["value_ok"], True)


class StudyTests(unittest.TestCase):
    def test_prefix_discards_late_fields_before_reading_them(self):
        left = {"day": NEW, "start": OLD, "span": [OLD, *EXPECTED[:-1]],
                "nominal": old_path()[:-1], "actions": []}
        right = {"day": CLOSE, "start": NEW, "span": [NEW, DAY, AFTER, CLOSE],
                 "nominal": old_path()[-1:] + new_path(), "actions": []}
        changed = right | {"nominal": [*right["nominal"], {"date": AFTER}], "actions": [{"day": AFTER}]}
        grid = {OLD: EXPECTED, NEW: [DAY, AFTER, CLOSE, "2020-04-01"]}
        initial = _at_boundary(OLD, NEW, EXPECTED, left, right, grid)
        isolated = _at_boundary(OLD, NEW, EXPECTED, left, changed, grid)
        self.assertEqual(initial, isolated)

    def test_closed_chain_excludes_gaps_and_keeps_distinct_issues(self):
        chain = Chains()
        chain.add("a", "b", {"one": False, "two": True})
        chain.add("b", "c", {"one": False})
        chain.add("c", "d", {"two": False})
        self.assertEqual(chain.finish(), {
            ("one", "a", "c"): (2, False),
            ("two", "a", "b"): (1, True),
            ("two", "c", "d"): (1, False),
        })

    def test_one_month_jump_and_right_censor_are_explicit(self):
        with self.assertRaises(ValueError):
            carry(OLD, "2020-03-31", "TEST", "2020-04-01", [], [])
        empty = carry(OLD, NEW, ISSUE, DAY, [], [])
        self.assertIsNone(empty["quantity_ok"])
        self.assertEqual(empty["delivery"], "UNKNOWN")
