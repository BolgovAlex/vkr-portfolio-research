"""Авторские проверки допуска входов одного окна"""

from dataclasses import replace
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r22 import packets
from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2.checks import TEST_STOCK, days, expect, sample_order
from research.hq_reviews.r27.results.sol_2.inputs import seal_files, trusted
from research.hq_reviews.r27.results.sol_2.window import (
    Close, DatedSession, FILL_FIELDS, PACKET_FIELDS, Window, encode_csv, execute_window,
)


W = Window("H", "2020-01-31", "2020-02-03", "2020-02-06", "SIGNAL", ledger.ON)
CAL = ledger.Calendar(("2020-02-03", "2020-02-04", "2020-02-05", "2020-02-06"),
                      {"2020-02-03": ledger.Settlement("2020-02-05", "2020-02-05", "2020-02-06")})


class NoPrices:
    def __iter__(self):
        raise AssertionError("price stream read before trust and packet checks")


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.state = ledger.initial(W.model, W.signal, W.mode, "100000", {TEST_STOCK: 1})
        self.snap = ledger.snapshot(self.state)
        self.order, self.fill = sample_order(W, TEST_STOCK, -1, -1, held=1)
        self.files = seal_files(W, [self.order], [self.fill])
        self.trust = trusted(self.snap["sha256"], self.files)
        self.feed = days(W, CAL, W.execution, price_by_sid={TEST_STOCK: "100"})

    def test_hashes_checked_before_access_to_prices_or_fills(self):
        other = seal_files(W, [], [])
        expect("STOP", "packets_sha256_mismatch", execute_window, W, CAL, self.snap,
               replace(other, fills=b"not CSV"), self.trust, NoPrices(), through=W.execution)
        expect("STOP", "orders_sha256_mismatch", execute_window, W, CAL, self.snap,
               replace(self.files, orders=other.orders, fills=b"not CSV"), self.trust, NoPrices(), through=W.execution)

    def test_expected_snapshot_digest_is_mandatory(self):
        expect("UNKNOWN", "unproved_snapshot_sha256", execute_window, W, CAL, self.snap,
               self.files, replace(self.trust, snapshot=""), NoPrices(), through=W.execution)

    def test_alternate_snapshot_with_self_consistent_hash_is_rejected(self):
        wrong = ledger.snapshot(replace(self.state, positions=((TEST_STOCK, 2),)))
        expect("STOP", "snapshot_hash_mismatch", execute_window, W, CAL, wrong,
               self.files, self.trust, NoPrices(), through=W.execution)
        wrong_mode = ledger.snapshot(replace(self.state, mode=ledger.AFTER))
        expect("STOP", "snapshot_book_date_or_mode", execute_window, W, CAL, wrong_mode,
               self.files, trusted(wrong_mode["sha256"], self.files), NoPrices(), through=W.execution)

    def test_restored_position_must_equal_saved_submission(self):
        wrong = seal_files(W, [dict(self.order, held_at_signal="2")], [self.fill])
        expect("STOP", "held_at_signal_mismatch", execute_window, W, CAL, self.snap,
               wrong, trusted(self.snap["sha256"], wrong), NoPrices(), through=W.execution)

    def test_r22_receipt_binds_the_original_order_even_with_new_byte_digest(self):
        changed = replace(self.files, orders=encode_csv(packets.FIELDS, [dict(self.order, order_limit_usd="99")]))
        expect("STOP", "r22_manifest_or_keys", execute_window, W, CAL, self.snap,
               changed, trusted(self.snap["sha256"], changed), NoPrices(), through=W.execution)

    def test_limit_has_to_use_the_cent_grid_even_if_sealed(self):
        wrong = seal_files(W, [dict(self.order, order_limit_usd="100.001")], [self.fill])
        expect("STOP", "limit_outside_cent_grid", execute_window, W, CAL, self.snap,
               wrong, trusted(self.snap["sha256"], wrong), NoPrices(), through=W.execution)

    def test_fill_key_mutation_cannot_pass_by_same_count(self):
        feed = replace(self.files, fills=encode_csv(FILL_FIELDS, [dict(self.fill, security_id="TEST.SUBSTITUTE")]))
        why = expect("STOP", "unexpected_fill_key", execute_window, W, CAL, self.snap,
                     feed, self.trust, NoPrices(), through=W.execution)
        self.assertEqual(why["security_id"], "TEST.SUBSTITUTE")

    def test_duplicate_fill_reports_its_full_key(self):
        duplicated = replace(self.files, fills=encode_csv(FILL_FIELDS, [self.fill, self.fill]))
        why = expect("STOP", "duplicate_packet_or_trade_key", execute_window, W, CAL, self.snap,
                     duplicated, self.trust, NoPrices(), through=W.execution)
        self.assertEqual(tuple(why[k] for k in packets.TRADE),
                         (W.model, W.signal, W.execution, TEST_STOCK))

    def test_missing_fill_is_unknown_and_empty_declared_package_passes(self):
        empty = seal_files(W, [], [])
        expect("UNKNOWN", "missing_fill", execute_window, W, CAL, self.snap,
               replace(self.files, fills=empty.fills), self.trust, NoPrices(), through=W.execution)
        result = execute_window(W, CAL, self.snap, empty, trusted(self.snap["sha256"], empty), self.feed,
                                through=W.execution)
        self.assertFalse(result.issues)
        self.assertFalse(result.checkpoint["queue"])
        self.assertEqual(result.daily[0].equity, 100)
        undeclared = replace(empty, packets=encode_csv(PACKET_FIELDS, []))
        expect("UNKNOWN", "one_declared_package_required", execute_window, W, CAL, self.snap,
               undeclared, trusted(self.snap["sha256"], undeclared), NoPrices(), through=W.execution)

    def test_price_needs_complete_signal_date_issuer_key(self):
        other = (replace(self.feed[0], closes=(Close("2019-12-31", W.execution, TEST_STOCK, "100", "PASS"),)),)
        expect("STOP", "price_key_outside_window", execute_window, W, CAL, self.snap,
               self.files, self.trust, other, through=W.execution)

    def test_close_status_and_given_execution_agree(self):
        blocked = (replace(self.feed[0], closes=(Close(W.signal, W.execution, TEST_STOCK, None, "STOP", "bad_basis"),)),)
        why = expect("STOP", "bad_basis", execute_window, W, CAL, self.snap,
                     self.files, self.trust, blocked, through=W.execution)
        self.assertEqual(why["action"], "execution_price")
        altered = days(W, CAL, W.execution, price_by_sid={TEST_STOCK: "101"})
        expect("STOP", "fill_close_mismatch", execute_window, W, CAL, self.snap,
               self.files, self.trust, altered, through=W.execution)

    def test_missing_session_and_boundary_date_are_rejected(self):
        expect("UNKNOWN", "missing_or_wrong_sessions", execute_window, W, CAL, self.snap,
               self.files, self.trust, (), through=W.execution)
        expect("STOP", "window_schedule", execute_window, W, CAL, self.snap,
               self.files, self.trust, (), through="2020-02-02")

    def test_queue_and_checkpoint_use_the_exact_given_fill(self):
        result = execute_window(W, CAL, json.loads(json.dumps(self.snap)), self.files, self.trust,
                                self.feed, through=W.execution)
        self.assertEqual(result.checkpoint["queue"][0]["net"], "9997/100")
        self.assertEqual(result.daily[-1].unsettled, ledger.money("99.97"))
        self.assertEqual(result.daily[-1].settled, 100000)
        self.assertEqual(result.checkpoint_sha256, result.checkpoint["sha256"])
        self.assertIsNone(result.next_decision)
        self.assertEqual(self.snap["positions"], ((TEST_STOCK, 1),))

    def test_missing_handoff_preserves_the_attested_end_balance(self):
        feed = days(W, CAL, W.boundary, price_by_sid={TEST_STOCK: "100"})
        result = execute_window(W, CAL, self.snap, self.files, self.trust, feed)
        self.assertEqual(result.issues[-1]["reason"], "unproved_next_signal")
        self.assertEqual(result.issues[-1]["status"], "UNKNOWN")
        self.assertEqual(result.checkpoint["as_of"], W.boundary)
        self.assertIsNone(result.next_decision)

    def test_uncertified_empty_events_do_not_prove_a_day(self):
        empty = seal_files(W, [], [])
        missing = DatedSession(W.execution, self.feed[0].closes, (), False)
        expect("UNKNOWN", "unproved_session_inputs", execute_window, W, CAL, self.snap,
               empty, trusted(self.snap["sha256"], empty), (missing,), through=W.execution)


if __name__ == "__main__":
    unittest.main()
