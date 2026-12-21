"""Искусственные продолжения и отрицательные пробы двух сторон счета."""
from dataclasses import replace
from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))
from accounting import open_account, settle, sweep, validate_ledger
from market_inputs import Case, Order, Snapshot
from run import evaluate, simulate


ASKS = ((1000100, 100), (1000300, 150))
BIDS = ((999900, 100), (999700, 150))
MID = Q(100)
BOUND = 36_000_000_000_000


def order(side, qty, limit):
    return Order("synthetic", "synthetic", "SYN", BOUND, BOUND, 0, side, qty, 0, limit)


def market(asks=ASKS, bids=BIDS):
    return Snapshot("SYN", BOUND, 1, BOUND * 1000 - 1, 1, asks, bids, "OK", "")


def row(side, qty, limit, levels):
    item = order(side, qty, limit)
    result, _ = sweep(side, qty, limit, levels)
    start = open_account(item, True, MID)
    return item, result, start, settle(item, result, start)


class Probes(unittest.TestCase):
    def test_exact_buy_and_decomposition(self):
        _, fill, before, after = row("BUY", 200, 1000300, ASKS)
        self.assertEqual((fill.status, fill.visible_shares, fill.vwap_usd, fill.fee_usd),
                         ("FULL", 200, Q("100.02"), Q("6.0012")))
        self.assertEqual((before.settled, before.reserved, after.settled, after.released, after.unsettled),
                         (Q("20012.0018"), Q("20012.0018"), Q("2.0006"), Q("2.0006"), 0))
        self.assertEqual((after.mark_effect, after.change), (-4, Q("-10.0012")))
        best = Q(ASKS[0][0], 10_000)
        self.assertEqual(10_000 * (fill.vwap_usd - MID) / MID, 2)
        self.assertEqual(10_000 * (best - MID) / MID, 1)
        self.assertEqual(10_000 * (fill.vwap_usd - best) / MID, 1)

    def test_mirror_sale_and_pending_cash(self):
        _, fill, before, after = row("SELL", 200, 999700, BIDS)
        self.assertEqual((fill.status, fill.visible_shares, fill.vwap_usd, fill.fee_usd),
                         ("FULL", 200, Q("99.98"), Q("5.9988")))
        self.assertEqual((before.settled, before.shares, after.settled, after.shares), (0, 200, 0, 0))
        self.assertEqual((after.unsettled, after.mark_effect, after.change),
                         (Q("19990.0012"), -4, Q("-9.9988")))

    def test_exact_partial_at_visible_boundary(self):
        for side, limit, levels in (("BUY", 1000300, ASKS), ("SELL", 999700, BIDS)):
            with self.subTest(side=side):
                _, fill, _, _ = row(side, 300, limit, levels)
                self.assertEqual((fill.status, fill.reason, fill.visible_shares, fill.unfilled_visible),
                                 ("PARTIAL", "", 250, 50))

    def test_known_unfilled_below_next_price(self):
        fill, _ = sweep("BUY", 300, 1000200, ASKS)
        self.assertEqual((fill.status, fill.visible_shares, fill.unfilled_visible), ("PARTIAL", 100, 200))

    def test_depth_keeps_conditional_not_final_balance(self):
        case = Case(order("BUY", 300, 1000400), market(), market())
        fills, ledger, visible, _ = evaluate([case], [])
        self.assertEqual((fills[0][1], fills[0][2], fills[0][3], fills[0][-1]), ("UNKNOWN", 250, 50, "DEPTH"))
        self.assertEqual(ledger[0][3], "UNRESOLVED")
        self.assertEqual(ledger[0][11:], (None,) * 8)
        self.assertEqual(visible[0][3], "VISIBLE_ONLY")
        self.assertEqual(visible[0][11], 250)
        self.assertEqual(visible[0][13], 0)
        self.assertEqual(visible[0][-3], Q("-13.00165"))

    def test_known_refusal_releases_full_reserve(self):
        for side, levels in (("BUY", ASKS), ("SELL", BIDS)):
            with self.subTest(side=side):
                _, fill, before, after = row(side, 300, 1000000, levels)
                self.assertEqual((fill.status, fill.visible_shares, fill.vwap_usd, fill.gross_usd, fill.fee_usd),
                                 ("REJECT", 0, None, 0, 0))
                self.assertEqual((before.shares, before.settled, before.reserved),
                                 (after.shares, after.settled, after.released))
                self.assertEqual(after.change, 0)

    def test_unknown_signal_and_arrival_have_blank_fill_values(self):
        good = market()
        cases = (Case(order("BUY", 200, None), None, good),
                 Case(order("BUY", 200, 1000300), good, None))
        for case, reason in zip(cases, ("SIGNAL", "ARRIVAL")):
            with self.subTest(reason=reason):
                fill, _ = simulate(case)
                self.assertEqual((fill.status, fill.reason), ("UNKNOWN", reason))
                self.assertEqual((fill.visible_shares, fill.unfilled_visible, fill.vwap_usd,
                                  fill.gross_usd, fill.fee_usd), (None,) * 5)

    def test_second_order_cannot_reuse_consumed_volume(self):
        first, leftover = sweep("BUY", 200, 1000300, ASKS)
        second, exhausted = sweep("BUY", 100, 1000300, leftover)
        independent, _ = sweep("BUY", 100, 1000300, ASKS)
        self.assertEqual((first.visible_shares, leftover), (200, ((1000300, 50),)))
        self.assertEqual((second.status, second.visible_shares, second.vwap_usd, exhausted),
                         ("PARTIAL", 50, Q("100.03"), ()))
        self.assertEqual(independent.visible_shares, 100)

    def test_missing_commission_is_rejected(self):
        item, fill, start, after = row("BUY", 200, 1000300, ASKS)
        with self.assertRaisesRegex(ValueError, "missing_commission"):
            validate_ledger(item, replace(fill, fee_usd=None), start, after)

    def test_double_debit_even_when_other_fields_are_adjusted(self):
        item, fill, start, after = row("BUY", 200, 1000300, ASKS)
        extra = after.fee
        doubled = replace(after, settled=after.settled - extra, released=after.released - extra,
                          nav=after.nav - extra, change=after.change - extra)
        with self.assertRaisesRegex(ValueError, "reserve_release_mismatch"):
            validate_ledger(item, fill, start, doubled)

    def test_premature_sale_cash_even_if_nav_matches(self):
        item, fill, start, after = row("SELL", 200, 999700, BIDS)
        premature = replace(after, settled=after.unsettled, unsettled=Q(0))
        with self.assertRaisesRegex(ValueError, "premature_sale_cash"):
            validate_ledger(item, fill, start, premature)

    def test_lost_fee_on_account_even_if_cash_matches(self):
        item, fill, start, after = row("SELL", 200, 999700, BIDS)
        with self.assertRaisesRegex(ValueError, "fee_posting_mismatch"):
            validate_ledger(item, fill, start, replace(after, fee=Q(0)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
