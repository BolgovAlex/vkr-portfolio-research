"""Авторские проверки интерфейса и атомарности перехода"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from month_ledger import (
    AFTER, ON, Calendar, Settlement, advance, initial, measure, money, restore, signal_rows, snapshot, validate,
)
from probes import event, expected_error, frozen, session, trade


D0 = "2020-01-30"
D1 = "2020-01-31"
D2 = "2020-02-03"
D3 = "2020-02-04"
D4 = "2020-02-05"
CALENDAR = Calendar((D0, D1, D2, D3, D4), {D1: Settlement(D3, D3, D4)})


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.open = initial("H", D0, ON, "0", {"TEST_A": 1})
        self.sale = session(D1, fills=(trade(D0, D1, "TEST_A", -1),))

    def test_receipt_delayed_in_both_modes_and_counted_once(self):
        for mode, release in ((ON, D3), (AFTER, D4)):
            origin = replace(self.open, mode=mode)
            sold = advance(origin, CALENDAR, self.sale)
            self.assertEqual((sold.valuation.settled, sold.valuation.unsettled), (0, money("99.97")))
            state = restore(json.loads(frozen(sold.state)), CALENDAR)
            for d in (D2, D3, D4):
                result = advance(state, CALENDAR, session(d))
                self.assertEqual(result.valuation.nav, money("99.97"))
                self.assertEqual(len(result.released), int(d == release))
                self.assertEqual(result.valuation.settled, money("99.97") if d >= release else 0)
                state = result.state

    def test_sale_and_payment_cannot_fund_buys_same_day(self):
        both = self.sale.fills + (trade(D0, D1, "OTHER", 1, "1"),)
        expected_error("STOP", "insufficient_cash_before_payments", advance, self.open, CALENDAR,
                       session(D1, fills=both, closes={"OTHER": money(1)}))
        self.assertEqual(self.open.positions, (("TEST_A", 1),))
        old = initial("H", "2020-01-29", ON, "0", {"TEST_A": 1})
        right = event(D0, "TEST_A", D0, "1", D1, "1")
        opened = advance(old, CALENDAR, session(D0, closes={"TEST_A": money(100)}, events=(right,)))
        current = session(D1, fills=(trade(D0, D1, "OTHER", 1, "1"),), events=(event(D1, "TEST_A", D0, "1"),),
                          closes={"TEST_A": money(100), "OTHER": money(1)})
        expected_error("STOP", "insufficient_cash_before_payments", advance, opened.state, CALENDAR, current)

    def test_dividend_amount_checked_against_pretrade_holding(self):
        event_zero = event(D1, "TEST_A", D1, "0", D3, "1")
        expected_error("STOP", "amount_does_not_match_pretrade_shares", advance, self.open, CALENDAR,
                       session(D1, fills=self.sale.fills, events=(event_zero,)))
        accurate = event(D1, "TEST_A", D1, "1", D3, "1")
        result = advance(self.open, CALENDAR, session(D1, fills=self.sale.fills, events=(accurate,)))
        self.assertEqual(result.valuation.rights, 1)
        self.assertFalse(result.state.positions)

    def test_no_missing_or_double_session(self):
        sold = advance(self.open, CALENDAR, self.sale)
        expected_error("STOP", "nonconsecutive_or_replayed_session", advance, sold.state, CALENDAR, self.sale)
        expected_error("STOP", "nonconsecutive_or_replayed_session", advance, sold.state, CALENDAR, session(D3))
        expected_error("UNKNOWN", "unproved_session_inputs", advance, sold.state, CALENDAR,
                       session(D2, certified=False))

    def test_bad_fill_charge_and_duplicate_are_rejected(self):
        fill = self.sale.fills[0]
        expected_error("STOP", "wrong_commission", advance, self.open, CALENDAR,
                       session(D1, fills=(replace(fill, fee=fill.fee * 2),)))
        expected_error("STOP", "duplicate_trade", advance, self.open, CALENDAR,
                       session(D1, fills=(fill, fill)))
        expected_error("STOP", "sale_exceeds_held_shares", advance, self.open, CALENDAR,
                       session(D1, fills=(trade(D0, D1, "TEST_A", -2),)))

    def test_retained_position_needs_quote_only_when_positive(self):
        expected_error("UNKNOWN", "unproved_close", advance, self.open, CALENDAR, session(D1))
        sold = advance(self.open, CALENDAR, self.sale)
        self.assertFalse(sold.state.positions)
        self.assertEqual(measure(sold.state, {}).equity, 0)
        expected_error("UNKNOWN", "incomplete_positions", advance, replace(self.open, complete=False),
                       CALENDAR, self.sale)

    def test_rights_and_queue_reject_tampered_checkpoint(self):
        accrued = event(D1, "TEST_A", D1, "1", D4, "1")
        sold = advance(self.open, CALENDAR, session(D1, fills=self.sale.fills, events=(accrued,)))
        payload = snapshot(sold.state)
        self.assertEqual(restore(json.loads(json.dumps(payload)), CALENDAR), sold.state)
        duplicate = replace(sold.state, queue=sold.state.queue * 2)
        expected_error("STOP", "duplicate_obligation", validate, duplicate, CALENDAR)
        expected_error("STOP", "settlement_changed_since_snapshot", restore, payload,
                       Calendar(CALENDAR.sessions, {D1: Settlement(D3, D4, None)}))
        expected_error("STOP", "invalid_open_right", validate,
                       replace(sold.state, paid_rights=(("TEST_A", D1),)), CALENDAR)

    def test_incomplete_position_list_cannot_pass_checkpoint_hash(self):
        complete = snapshot(self.open)
        truncated = dict(complete, positions=())
        expected_error("STOP", "snapshot_hash_mismatch", restore, truncated, CALENDAR)
        forged = snapshot(replace(self.open, positions=()))
        with self.assertRaisesRegex(ValueError, "snapshot_hash_mismatch"):
            restore(forged, CALENDAR, expected_sha256=complete["sha256"])

    def test_handoff_uses_own_held_and_supplied_active_order_marks(self):
        close = measure(self.open, {"TEST_A": money(100)})
        state, rows = signal_rows(self.open, ["TEST_B"], {"TEST_A": money(100), "TEST_B": money(50)}, close)
        self.assertEqual(state["nav_usd"], 100)
        self.assertEqual([(r["security_id"], r["held_shares"]) for r in rows], [("TEST_A", 1), ("TEST_B", 0)])
        expected_error("STOP", "signal_marks_disagree_with_close", signal_rows, self.open, ["TEST_B"],
                       {"TEST_A": money(101), "TEST_B": money(50)}, close)

    def test_unknown_settlement_keeps_amount_in_nav_but_not_in_cash(self):
        uncertain = Calendar(CALENDAR.sessions, {})
        sold = advance(self.open, uncertain, self.sale)
        self.assertEqual((sold.valuation.settled, sold.valuation.unsettled), (0, money("99.97")))
        self.assertEqual(sold.issues[0]["status"], "UNKNOWN")
        next_state = advance(restore(snapshot(sold.state), uncertain), uncertain, session(D2))
        self.assertEqual((next_state.valuation.settled, next_state.valuation.nav), (0, money("99.97")))


if __name__ == "__main__":
    unittest.main()
