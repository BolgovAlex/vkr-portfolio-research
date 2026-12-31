import copy
import importlib.util
import subprocess
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from api import FIELDS, QUOTE, core_weights, lots, snapshot
from query import display, request
from study import account_totals, account_view, calculate, feed, freeze, holder


START = "2021-10-29"
END = "2021-11-30"
FIRST = "2021-11-01"
EDGE = "2021-12-01"
ISSUE = "TEST-CUSIP"
TICKER = "SYN-200112"


def member(*, cusip: str | None = ISSUE, permno: str | None = None, observed=True, missing=()):
    return {
        "cusip": cusip, "permno": permno, "observed": observed,
        "values": {key: None if key in missing else 0 for key in FIELDS},
    }


def signal(day=START, members=None):
    return {"day": day, "members": {TICKER: member()} if members is None else members}


def nominal(anchor, day, *, kind="path", price=100, **edits):
    return dict(
        dict(anchor=anchor, date=day, kind=kind, security_id=ISSUE, price=price, quote=QUOTE, factor=1,
             basis_failure=False, event="no_recorded_event" if kind == "entry" else None),
        **edits,
    )


def frame(events=None):
    return {
        "start": START, "day": END, "span": [START, FIRST, END],
        "nominal": [nominal(START, FIRST, kind="entry"), nominal(START, FIRST), nominal(START, END)],
        "actions": [] if events is None else events,
    }


def right_frame(price=100):
    return {
        "start": END, "day": feed.END, "span": [END, EDGE, feed.END],
        "nominal": [nominal(START, EDGE), nominal(END, EDGE, kind="entry", price=price),
                    nominal(END, EDGE, price=price)],
        "actions": [],
    }


def calendar(days):
    return days, {day: index for index, day in enumerate(days)}


class SnapshotTests(unittest.TestCase):
    def test_exact_membership_and_missing_field_and_zero(self):
        incoming = signal(members={
            TICKER: member(observed=False),
            "ONLY_PERMNO": member(cusip=None, permno="TEST-PERMNO", missing=(FIELDS[-1],)),
            "MISSING_CORE": member(missing=(FIELDS[0],)),
            "NO_KEY": member(cusip=None),
        })
        original = copy.deepcopy(incoming)
        rows = snapshot(incoming)["members"]
        self.assertEqual(list(rows), list(incoming["members"]))
        self.assertIs(rows[TICKER]["core"], True)
        self.assertIs(rows[TICKER]["full"], True)
        self.assertFalse(rows[TICKER]["observed"])
        self.assertIs(rows["ONLY_PERMNO"]["core"], True)
        self.assertIs(rows["ONLY_PERMNO"]["full"], False)
        self.assertEqual(rows["ONLY_PERMNO"]["permno"], "TEST-PERMNO")
        self.assertEqual(rows["ONLY_PERMNO"]["reason"], "MISSING_FULL_FIELDS")
        self.assertEqual(rows["MISSING_CORE"]["reason"], "MISSING_CORE_FIELDS")
        self.assertEqual(rows["NO_KEY"]["reason"], "NO_DATED_KEY")
        self.assertEqual(incoming, original)

    def test_deleted_required_key_is_not_a_value_gap(self):
        source = member()
        del source["values"][FIELDS[0]]
        with self.assertRaisesRegex(ValueError, "Структура входных полей"):
            snapshot(signal(members={TICKER: source}))

    def test_core_cap_and_empty_cash(self):
        low = snapshot(signal(members={str(i): member() for i in range(3)}))
        w, cash = core_weights(low)
        self.assertEqual(set(w.values()), {Fraction(1, 10)})
        self.assertEqual(cash, Fraction(7, 10))
        higher = snapshot(signal(members={str(i): member() for i in range(20)}))
        weights, cash = core_weights(higher)
        self.assertEqual(set(weights.values()), {Fraction(1, 25)})
        self.assertEqual(cash, Fraction(1, 5))
        empty = snapshot(signal(members={TICKER: member(cusip=None)}))
        self.assertEqual(core_weights(empty), ({TICKER: Fraction(0)}, 1))

    def test_import_pure_api_by_file(self):
        spec = importlib.util.spec_from_file_location("assembly_role", Path(__file__).with_name("api.py"))
        assert spec is not None and spec.loader is not None
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        with patch.object(Path, "open", side_effect=AssertionError("Доступ к диску из API")):
            self.assertTrue(api.snapshot(signal())["members"][TICKER]["core"])


class LotTests(unittest.TestCase):
    def test_calendar_requires_exact_start_end_and_first_session(self):
        def direct_lots(start, end, first):
            incoming = {
                "start": start, "day": end, "span": [start, first, end],
                "nominal": [nominal(start, first, kind="entry")],
            }
            return lots(signal(start), {TICKER: Fraction(1, 10)}, incoming)[TICKER]

        valid = direct_lots("2021-11-30", "2021-12-31", "2021-12-01")
        self.assertEqual((valid["quantity"], valid["residual"]), (100, 0))

        for start, end, first, reason in (
            ("2021-11-30", "2021-12-31", "2021-12-23", "первая сессия XNYS 2021-12-01"),
            ("2021-11-30", "2021-12-30", "2021-12-01", "месячное закрытие 2021-12-31"),
            ("2021-11-29", "2021-12-31", "2021-11-30", "вне календаря месячных закрытий"),
        ):
            with self.subTest(start=start, end=end, first=first), self.assertRaisesRegex(ValueError, reason):
                direct_lots(start, end, first)

    def test_decimal_price_exact_floor_and_cash_residual(self):
        incoming = frame()
        incoming["nominal"][0]["price"] = "30.1"
        value = lots(signal(), {TICKER: Fraction(1, 1000)}, incoming)[TICKER]
        self.assertEqual(value, {
            "price": Fraction(301, 10), "quantity": 3, "residual": Fraction(97, 10), "reason": "OK",
        })

    def test_zero_weight_and_zero_by_rounding_are_different(self):
        incoming = frame()
        incoming["nominal"][0]["price"] = 101
        no_weight = lots(signal(), {TICKER: Fraction(0)}, incoming)[TICKER]
        priced_zero = lots(signal(), {TICKER: Fraction(1, 1000)}, incoming)[TICKER]
        self.assertEqual((no_weight["quantity"], no_weight["residual"], no_weight["reason"]), (0, 0, "ZERO_WEIGHT"))
        self.assertEqual((priced_zero["quantity"], priced_zero["residual"], priced_zero["reason"]), (0, 100, "BELOW_ONE_SHARE"))

    def test_other_anchor_late_entry_and_path_cannot_replace_assignment(self):
        incoming = frame()
        incoming["nominal"] = [
            nominal(START, FIRST), nominal("2021-09-30", FIRST, kind="entry"),
            nominal(START, "2021-11-02", kind="entry"),
        ]
        r = lots(signal(), {TICKER: Fraction(1, 10)}, incoming)[TICKER]
        self.assertEqual(r, {"price": None, "quantity": None, "residual": None, "reason": "NO_ENTRY"})

    def test_cusip_ambiguity_even_when_other_label_has_no_budget(self):
        s = signal(members={TICKER: member(), "OTHER": member()})
        w = {TICKER: Fraction(1, 10), "OTHER": Fraction(0)}
        r = lots(s, w, frame())[TICKER]
        self.assertEqual(r["reason"], "AMBIGUOUS_CUSIP")
        self.assertIsNone(r["quantity"])

    def test_invalid_assigned_quote_and_number_never_create_quantity(self):
        for edit, expected in (({"quote": "unresolved_price_basis"}, "QUOTE_UNKNOWN"),
                               ({"price": 0}, "INVALID_PRICE"), ({"price": True}, "INVALID_PRICE")):
            incoming = frame()
            incoming["nominal"][0].update(edit)
            r = lots(signal(), {TICKER: Fraction(1, 10)}, incoming)[TICKER]
            self.assertEqual(r["reason"], expected)
            self.assertIsNone(r["quantity"])
            self.assertIsNone(r["residual"])

    def test_duplicate_assignment_and_incomplete_weight_keys_refused(self):
        incoming = frame()
        incoming["nominal"].append(incoming["nominal"][0].copy())
        with self.assertRaisesRegex(ValueError, "Повтор назначения"):
            lots(signal(), {TICKER: Fraction(1, 10)}, incoming)
        with self.assertRaisesRegex(ValueError, "Веса должны"):
            lots(signal(), {}, frame())


class AccountTests(unittest.TestCase):
    def test_missing_session_masks_only_dependent_state_and_keeps_old_mark(self):
        days = [FIRST, "2021-11-02", END, EDGE]
        old = frame()["nominal"] + [nominal(START, EDGE)]
        newer = right_frame()["nominal"][1:]
        r = holder(START, END, ISSUE, days, set(days), old, newer, [])
        self.assertEqual(r["old_edge_price"], 100)
        self.assertIsNone(r["old_units"])
        self.assertIsNone(r["quantity_ok"])
        self.assertIsNone(r["value_ok"])
        self.assertEqual(r["state"], "KEEP_OLD_IF_HELD")
        self.assertEqual(r["reason"], "OLD_CALENDAR_GAP")

    def test_quantity_and_conflicting_value_do_not_replace_previous_mark(self):
        decision = freeze(signal())
        account = account_view(decision, frame(), right_frame(price=101), calendar([START, FIRST, END, EDGE, feed.END]))
        r = account["holders"][TICKER]
        self.assertIs(r["quantity_ok"], True)
        self.assertIs(r["value_ok"], False)
        self.assertEqual(r["old_edge_price"], 100)
        self.assertEqual(r["delivery"], "UNKNOWN")
        self.assertEqual(r["state"], "KEEP_OLD_IF_HELD")
        totals = account_totals(decision, account)
        self.assertEqual(totals["transfer_quantity_weight"], Fraction(1, 10))
        self.assertEqual(totals["conflicting_value_weight"], Fraction(1, 10))
        self.assertEqual(totals["transfer_value_weight"], 0)

    def test_late_rows_not_passed_into_hold_or_lots(self):
        decision = freeze(signal())
        right = right_frame()
        wrong = right | {
            "nominal": [*right["nominal"], {"date": feed.END}],
            "actions": [{"day": feed.END}],
        }
        cal = calendar([START, FIRST, END, EDGE, feed.END])
        expected = account_view(decision, frame(), right, cal)
        changed = account_view(decision, frame(), wrong, cal)
        self.assertEqual(changed, expected)

    def test_all_decisions_frozen_before_processing_first_account(self):
        seen = []

        def decisions(_root):
            for day in feed.DAYS:
                seen.append(day)
                yield signal(day, {})

        def accounts(_root):
            self.assertEqual(tuple(seen), feed.DAYS)
            raise OSError("TEST")

        with patch.object(feed, "signals", side_effect=decisions), patch.object(feed, "accounts", side_effect=accounts):
            with self.assertRaisesRegex(OSError, "TEST"):
                calculate(Path("TEST"))


class QueryTests(unittest.TestCase):
    def test_default_reads_one_signal_and_never_opens_accounts(self):
        with (
            patch.object(feed, "signals", return_value=iter([signal()])) as source,
            patch.object(feed, "accounts", side_effect=AssertionError("Будущий файл закрыт")) as accounts,
        ):
            r = display(request(Path("TEST"), START))
            source.assert_called_once_with(Path("TEST"), first=START, through=START)
            accounts.assert_not_called()
        self.assertNotIn("after", r)
        self.assertEqual(r["signal"]["core_budget_usd"], "10000.00")
        self.assertNotIn("cusip", r["members"][TICKER])

    def test_after_keeps_original_signal_and_bounds_account_request(self):
        with (
            patch.object(feed, "signals", side_effect=lambda *a, **k: iter([signal()])),
            patch.object(feed, "accounts", return_value=iter([frame(), right_frame()])) as accounts,
            patch.object(feed, "sessions", return_value=[START, FIRST, END, EDGE, feed.END]),
        ):
            before = display(request(Path("TEST"), START))
            after = display(request(Path("TEST"), START, after=True))
            accounts.assert_called_once_with(Path("TEST"), first=END, through=feed.END)
        self.assertEqual(before["signal"], after["signal"])
        self.assertEqual(after["after"]["edge"], EDGE)
        self.assertEqual(after["after"]["rights_and_cash_receipt"], "UNKNOWN")

    def test_december_keeps_old_path_to_last_day_and_never_requests_january(self):
        last = {
            "start": END, "day": feed.END, "span": [END, EDGE, feed.END], "actions": [],
            "nominal": [nominal(END, EDGE, kind="entry"), nominal(END, EDGE), nominal(END, feed.END)],
        }
        with (
            patch.object(feed, "signals", return_value=iter([signal(END)])),
            patch.object(feed, "accounts", return_value=iter([last])) as accounts,
            patch.object(feed, "sessions", return_value=[END, EDGE, feed.END]),
        ):
            result = request(Path("TEST"), END, after=True)["after"]
            accounts.assert_called_once_with(Path("TEST"), first=feed.END, through=feed.END)
        status = result["holders"][TICKER]
        self.assertTrue(result["right_censored"])
        self.assertEqual(result["edge"], "2021-12-31")
        self.assertEqual(status["old_units"], 1)
        self.assertIsNone(status["quantity_ok"])
        self.assertEqual(status["reason"], "RIGHT_CENSORED")

    def test_isolated_cli_starts_without_private_directory(self):
        command = [sys.executable, "-I", "-B", str(Path(__file__).with_name("query.py")), "--help"]
        result = subprocess.run(command, capture_output=True, text=True, check=True)
        self.assertIn("--after", result.stdout)
