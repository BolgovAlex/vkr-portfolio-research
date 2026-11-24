import itertools
from dataclasses import replace
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np

from tools.s09 import stock_spin_off_ledger as ledger
from tools.s09 import dynamic_cushion_stocks as base

dates = tuple(date(2020, 10, 7) + timedelta(days=i) for i in range(5))
t0, t1, ex, t3, t4 = dates
PARENT, CHILD = "parent", "child"
market = ledger.StockSpinOffMarket(
    dates=dates,
    prices={t0: {PARENT: 100, CHILD: 20}, t1: {PARENT: 100, CHILD: 20},
            ex: {PARENT: 92, CHILD: 20}, t3: {PARENT: 92, CHILD: 25},
            t4: {PARENT: 92, CHILD: 27}},
    actions={day: {} for day in dates},
    volume={(day, key) for day, key in itertools.product(dates, (PARENT, CHILD))},
    halts=set(),
    sale_release={day: day + timedelta(days=1) for day in dates},
    sale_lag={day: 1 for day in dates},
    distribution_release={},
    volatility=np.zeros(len(dates)),
    reference=1.0,
    rosters={},
    spin_offs={(ex, PARENT): ledger.SpinOff(CHILD, 2, 5)},
)
rule = {"sessions": len(dates) - 1, "baskets": {"test": {"whole_shares": False}},
        "trade_spacing": len(dates), "monthly_payment_usd": 0.0, "annual_loss_limit_usd": 100.0,
        "initial_usd": 1000.0, "equity_reference_weight": .2, "fee": 0.0}

def trace(quantity, market, *, sell_child=True, existing_child=2):
    def orders(day, market, basket, dynamic, amounts, *rest):
        if day == t0:
            return {PARENT: (quantity, 100), **({CHILD: (existing_child, 20)} if existing_child else {})}
        if day == t1:
            return {PARENT: (-min(quantity, 1), 1), **({CHILD: (-1, 1)} if existing_child else {})}
        if day >= ex:
            assert amounts.get(CHILD, 0.) <= existing_child
        if day == ex and sell_child and existing_child:
            return {CHILD: (-amounts[CHILD], 1)}
        return {}

    with patch.object(base, "allocation_signal", side_effect=orders):
        result = ledger.replay(market, rule, "test", 1, "archive_close", False)
    assert ledger.reconcile(market, rule, 1, "archive_close", result) < 1e-9
    return result


def test_stock_spin_off_valuation_and_execution_gates():
    # 7 × 2/5 = 2 whole and 0.8 fractional, alongside 2 existing child shares.
    daily, orders, fills, rejected, blocked = trace(7, market)
    marked = daily.set_index("date")
    assert np.isclose(marked.at[ex, "nav"], 1000)
    assert np.isclose(marked.at[ex, "cash"], 260)
    assert np.isclose(marked.at[ex, "equity"], 724)
    assert marked.at[ex, "spin_off_whole_entitlement_units"] == 2
    assert np.isclose(marked.at[ex, "spin_off_fractional_units"], .8)
    assert np.isclose(marked.at[t3, "spin_off_cash_in_lieu_mark_usd"], 20)
    assert np.isclose(marked.at[t3, "spin_off_undelivered_equity_mark_usd"], 50)
    assert np.isclose(marked.at[t3, "unsettled_sales"], 50)
    assert np.isclose(marked.at[t4, "cash"], 310)
    assert [row[2:4] for row in fills if row[1] == t3] == [(CHILD, -2.)]
    assert all(row[3] == "order_crosses_stock_distribution" for row in rejected if row[1] == ex)
    assert len([row for row in rejected if row[1] == ex]) == 2
    assert blocked is None

    # Sole ownership of the child by locked entitlement never creates a child
    # order. Its equity and NAV marks still move with the child quote.
    daily, orders, fills, _, blocked = trace(7, market, existing_child=0)
    marked = daily.set_index("date")
    assert np.isclose(marked.at[t3, "spin_off_undelivered_equity_mark_usd"], 50)
    assert np.isclose(marked.at[t4, "cash"], 300)
    assert np.isclose(marked.at[t4, "equity"], 698)
    assert all(row[2] != CHILD for row in [*orders, *fills]) and blocked is None

    # 1 × 2/5 is entirely a claim. On a marked-only day pre-existing child
    # shares cannot execute either, and no transfer is made into cash.
    mark_only = replace(market, valuation_only={(t3, CHILD)})
    daily, _, fills, rejected, blocked = trace(1, mark_only)
    marked = daily.set_index("date")
    assert marked.at[ex, "spin_off_whole_entitlement_units"] == 0
    assert np.isclose(marked.at[ex, "spin_off_cash_in_lieu_mark_usd"], 8)
    assert np.isclose(marked.at[t4, "spin_off_cash_in_lieu_mark_usd"], 10.8)
    assert np.isclose(marked.at[t4, "cash"], 860)
    assert not any(row[1] >= ex for row in fills)
    assert (ex, t3, CHILD, "valuation_only") in rejected and blocked is None

    # Missing distribution mark blocks trading even if no shares are delivered.
    missing = replace(market, prices={**market.prices, ex: {PARENT: 92}})
    daily, _, _, _, blocked = trace(1, missing)
    assert daily.date.to_list() == [t0, t1]
    assert blocked == {"date": str(ex), "unknown_events": {}, "missing_marks": [CHILD]}

    # A claim also requires its own mark after the child shares have been sold.
    later_missing = replace(market, prices={**market.prices, t4: {PARENT: 92}})
    daily, _, fills, _, blocked = trace(7, later_missing)
    assert daily.date.to_list()[-1] == t3 and blocked["missing_marks"] == [CHILD]

    # Do not silently order a parent split and a distribution on the same day.
    try:
        replace(market, actions={**market.actions, ex: {PARENT: object()}})
    except ValueError as exc:
        assert "overlaps" in str(exc)
    else:
        raise AssertionError("same-day action must be rejected")
