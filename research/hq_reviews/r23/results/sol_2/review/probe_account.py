"""Независимые кассовые подмены на искусственном снимке с двумя уровнями."""
import argparse
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
import sys

MODULE = Path("research/hq_reviews/r23/results/sol_2")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(args.repo / MODULE))
    from accounting import open_account, settle, sweep, validate_ledger
    from market_inputs import Order

    def order(side, qty, limit):
        return Order("synthetic", "synthetic", "AMZN", 10**9, 10**9, 0, side, qty, 0, limit)

    def rejected(o, fill, start, end):
        try:
            validate_ledger(o, fill, start, end)
        except ValueError:
            return
        raise AssertionError("altered ledger accepted")

    offers = ((1000100, 100), (1000300, 150))
    bids = ((999900, 100), (999700, 150))
    first, rest = sweep("BUY", 200, 1000300, offers)
    buy = order("BUY", 200, 1000300)
    origin = open_account(buy, True, F(100))
    result = settle(buy, first, origin)
    assert first.fee_usd == F("6.0012")
    assert first.vwap_usd == F("100.02") and first.status == "FULL" and first.visible_shares == 200
    best_price, mid = F(offers[0][0], 10_000), F(100)
    assert 10_000 * (best_price-mid) / mid == 1
    assert 10_000 * (first.vwap_usd-best_price) / mid == 1
    assert result.change == F("-10.0012") and result.mark_effect == -4
    assert result.released == result.settled == F("2.0006") and result.unsettled == 0
    assert rest == ((1000300, 50),)
    follow, exhausted = sweep("BUY", 100, 1000300, rest)
    second = order("BUY", 100, 1000300)
    second_result = settle(second, follow, open_account(second, True, F(100)))
    assert follow.status == "PARTIAL" and follow.visible_shares == 50 and follow.unfilled_visible == 50
    assert not exhausted and second_result.mark_effect == F("-1.5") and follow.fee_usd == F("1.50045")
    print("PASS sequential 200 then 50, exactly exhausted without reusing volume")

    sell = order("SELL", 200, 999700)
    mirrored, _ = sweep("SELL", 200, 999700, bids)
    sale_start = open_account(sell, True, F(100))
    sale = settle(sell, mirrored, sale_start)
    assert mirrored.fee_usd == F("5.9988")
    assert sale.settled == 0 and sale.unsettled == F("19990.0012") and sale.change == F("-9.9988")
    rejected(sell, mirrored, sale_start, replace(sale, unsettled=0, settled=sale.unsettled))
    print("PASS mirrored sale and premature settled proceeds rejected with unchanged NAV")

    partial, _ = sweep("BUY", 300, 1000300, offers)
    unknown, _ = sweep("BUY", 300, 1000400, offers)
    reject, _ = sweep("BUY", 300, 1000000, offers)
    assert (partial.status, partial.visible_shares, partial.unfilled_visible) == ("PARTIAL", 250, 50)
    assert (unknown.status, unknown.reason, unknown.visible_shares, unknown.unfilled_visible) == ("UNKNOWN", "DEPTH", 250, 50)
    assert reject.status == "REJECT" and reject.visible_shares == reject.gross_usd == reject.fee_usd == 0
    assert reject.vwap_usd is None
    print("PASS HQ 200/300 example, spread and depth split, exact/ranged/zero outcomes")

    rejected(buy, replace(first, fee_usd=None), origin, result)
    rejected(buy, first, origin, replace(result, settled=result.settled-first.fee_usd,
                                         nav=result.nav-first.fee_usd, change=result.change-first.fee_usd))
    print("PASS missing fee and repeated fee debit rejected")


if __name__ == "__main__":
    main()
