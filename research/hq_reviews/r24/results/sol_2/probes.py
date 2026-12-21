"""Искусственные проверки исполнения, кассы и полноты R24"""

from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from controls import Control, Order, prefix_execution
from inputs import verified_table
from ledger import Position, flows_for, opening_account, post, validate_archive, validate_posting


C = F(100)
GAP = F("0.10")
LEVELS = ((1, F(0)), (1, GAP))
BUY = Order("2020-01-02", "SYN_BUY", "BUY", "H", "2019-12-31", 0, C, 3, F(101), F("0.09"))
SELL = Order("2020-01-02", "SYN_SELL", "SELL", "H", "2019-12-31", 10, C, 3, F(99), F("0.09"))
POSITIONS = {"SYN_BUY": Position(0, F(100), C), "SYN_SELL": Position(10, F(98), C)}
OPEN = {
    "settled_usd": "1000", "unsettled_usd": "0", "rights_usd": "7", "nav_usd": "1987",
}
ACCOUNT = {
    "orders": "2", "signal_cash_usd": "1000", "signal_nav_usd": "1987", "reserved_usd": "303.0909",
    "payment_after_trades_usd": "25", "closing_rights_usd": "4", "archive_cash_usd": "724.91",
    "archive_pending_usd": "299.91", "archive_equity_usd": "1000", "archive_fee_usd": "0.18",
    "archive_nav_usd": "2028.82",
}


def control(order, levels):
    return Control(*order.key, "LIMIT", "FREE_CAP", order.qty, sum(n for n, _ in levels),
                   *prefix_execution(order.side, order.qty, order.close_usd, order.limit_usd, levels))


class Probes(unittest.TestCase):
    def setUp(self):
        self.orders = (BUY, SELL)
        self.account = opening_account(ACCOUNT, OPEN, POSITIONS, self.orders)
        self.partial = [control(order, LEVELS) for order in self.orders]
        self.flows = flows_for(POSITIONS, self.orders, self.partial)
        self.posting = post(self.account, self.flows)

    def test_exact_purchase_and_shared_prefix(self):
        self.assertEqual(prefix_execution("BUY", 3, C, F(101), LEVELS), (2, GAP, F("200.10"), F("0.06003")))
        self.assertEqual(prefix_execution("BUY", 1, C, F(101), LEVELS), (1, 0, 100, F("0.03")))
        self.assertEqual(prefix_execution("BUY", 2, C, F(101), LEVELS),
                         prefix_execution("BUY", 3, C, F(101), LEVELS))

    def test_mirrored_sale(self):
        self.assertEqual(prefix_execution("SELL", 3, C, F(99), LEVELS), (2, GAP, F("199.90"), F("0.05997")))
        self.assertEqual(self.posting.pending, F("199.84003"))
        self.assertEqual(self.posting.cash, F("824.83997"))
        self.assertEqual(self.posting.nav, F("2028.68"))

    def test_inclusive_limit_and_equal_close(self):
        self.assertEqual(prefix_execution("BUY", 1, C, C, ((1, F(0)),)), (1, 0, 100, F("0.03")))
        at_limit = [control(BUY, ((3, F(1)),)), control(SELL, ((3, F(1)),))]
        flow = flows_for(POSITIONS, self.orders, at_limit)
        posted = post(self.account, flow)
        self.assertEqual(posted.buy_debit, self.account.reserve)
        self.assertEqual(posted.released, 0)

    def test_zero_capacity_releases_reserve_and_leaves_positions(self):
        checks = [control(order, ()) for order in self.orders]
        posting = post(self.account, flows_for(POSITIONS, self.orders, checks))
        self.assertEqual((posting.buy_debit, posting.pending, posting.fee), (0, 0, 0))
        self.assertEqual(posting.released, self.account.reserve)
        self.assertEqual(posting.equity, 1000)
        self.assertEqual(posting.nav, 2029)

    def test_wrong_order_after_the_prefix_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "order_or_limit"):
            prefix_execution("BUY", 1, C, F(101), ((1, GAP), (1, F(0))))

    def test_archive_full_zero_all_components(self):
        checks = [control(order, ((3, F(0)),)) for order in self.orders]
        posting = post(self.account, flows_for(POSITIONS, self.orders, checks))
        validate_archive(self.account, self.orders, checks, posting)
        with self.assertRaisesRegex(ValueError, "archive_cash"):
            validate_archive(replace(self.account, archive_cash=F(0)), self.orders, checks, posting)

    def test_no_purchase_funding_from_later_payment(self):
        row = dict(ACCOUNT, signal_cash_usd="200", signal_nav_usd="1187", payment_after_trades_usd="1000")
        state = dict(OPEN, settled_usd="200", nav_usd="1187")
        with self.assertRaisesRegex(ValueError, "reserve"):
            opening_account(row, state, POSITIONS, self.orders)

    def test_premature_sale_cash_is_rejected_even_with_same_nav(self):
        altered = replace(self.posting, cash=self.posting.cash + self.posting.pending, pending=F(0))
        with self.assertRaisesRegex(ValueError, "premature_sale_cash"):
            validate_posting(self.account, self.flows, altered)

    def test_double_fee_is_rejected(self):
        fee = self.flows.buy.fee
        altered = replace(
            self.posting, buy_debit=self.posting.buy_debit + fee, released=self.posting.released - fee,
            cash_before_payment=self.posting.cash_before_payment - fee, cash=self.posting.cash - fee,
            fee=self.posting.fee + fee, nav=self.posting.nav - fee,
        )
        with self.assertRaisesRegex(ValueError, "double_commission"):
            validate_posting(self.account, self.flows, altered)

    def test_missing_and_duplicate_fill_are_rejected(self):
        for checks in ([self.partial[0]], [self.partial[0], self.partial[0], self.partial[1]]):
            with self.assertRaisesRegex(ValueError, "fill_keys"):
                flows_for(POSITIONS, self.orders, checks)

    def test_oversale_is_rejected(self):
        orders = (BUY, replace(SELL, qty=11))
        with self.assertRaisesRegex(ValueError, "oversold_position"):
            opening_account(ACCOUNT, OPEN, POSITIONS, orders)
        checks = [self.partial[0], control(orders[1], ((11, F(0)),))]
        with self.assertRaisesRegex(ValueError, "oversold_position"):
            flows_for(POSITIONS, orders, checks)

    def test_opening_pending_cannot_be_substituted_for_cash_or_rights(self):
        with self.assertRaisesRegex(ValueError, "opening_pending"):
            opening_account(ACCOUNT, dict(OPEN, unsettled_usd="1", rights_usd="6"), POSITIONS, self.orders)

    def test_bad_width_localized_when_packet_key_is_readable(self):
        baseline = b"model,amount\nB,11\nH,22\nM,33\n"
        for damaged in (b"B,11,EXTRA\n", b"B\n"):
            observed = baseline.replace(b"B,11\n", damaged)
            issues = []
            with tempfile.TemporaryDirectory() as work, patch("inputs.expected_rows", return_value=baseline):
                folder = Path(work)
                (folder / "test.csv").write_bytes(observed)
                rows = verified_table(folder, "test.csv", "incorrect_pin", ("model", "amount"), ("model",), issues)
            self.assertEqual(rows, [{"model": "H", "amount": "22"}, {"model": "M", "amount": "33"}])
            self.assertEqual([(issue["reason"], issue.get("model")) for issue in issues],
                             [("table_hash", None), ("row_width", "B")])


if __name__ == "__main__":
    unittest.main()
