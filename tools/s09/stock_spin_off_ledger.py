"""Opt-in S09 ledger for distributions with unconfirmed cash in lieu.

Entitlement is measured before trading on its effective session. Whole
shares stay in an undelivered equity position until delivery is verified.
Fractional rights remain separate from shares and spendable cash. Both are
marked at the current child Close without inferring a sale or a credit date.

This file preserves the frozen S09 ledger and reuses its allocation and
execution policies. Replay and reconciliation maintain separate ledgers.
"""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from math import floor, isfinite

import numpy as np
import pandas as pd

from tools.s09 import dynamic_cushion_stocks as base
from tools.s09.goals_policy import _reserve_at

EPS, FUND = base.EPS, base.FUND


@dataclass(frozen=True)
class SpinOff:
    child: str
    numerator: int
    denominator: int

    def __post_init__(self):
        if not self.child or not isinstance(self.numerator, int) or not isinstance(self.denominator, int):
            raise ValueError("stock distribution ratio requires positive integer terms and a child")
        if self.numerator <= 0 or self.denominator <= 0:
            raise ValueError("stock distribution ratio must be positive")


@dataclass(frozen=True)
class StockSpinOffMarket(base.Market):
    # The caller must remove the exact replaced unknown event from actions.
    spin_offs: dict = field(default_factory=dict)
    valuation_only: set = field(default_factory=set)
    split_boundaries: set = field(default_factory=set)

    def __post_init__(self):
        used = defaultdict(set)
        for (day, parent), event in self.spin_offs.items():
            affected = {parent, event.child}
            if day not in self.dates or not parent or len(affected) != 2:
                raise ValueError(f"invalid stock distribution for {parent} on {day}")
            # This model makes no ordering assumption for overlapping actions
            # or linked distributions, including a same-session stock split.
            if affected & (used[day] | self.actions[day].keys()):
                raise ValueError(f"stock distribution overlaps another action for {parent} on {day}")
            used[day].update(affected)


def _distribution_boundaries(market):
    dates = defaultdict(list)
    for (day, parent), event in market.spin_offs.items():
        dates[parent].append(day)
        dates[event.child].append(day)
    for day, key in market.split_boundaries:
        dates[key].append(day)
    return dates


def replay(market, rule, basket, delay, mode, dynamic, *, mutation=None):
    dates = market.dates
    whole = rule['baskets'][basket]['whole_shares']
    schedule = base.dynamic_cushion.payout_schedule(rule)
    reserve_config = {'fixed_reserve_usd': 2 * rule['monthly_payment_usd'],
                      'rebalance_sessions': rule['trade_spacing'], 'adaptive_extra_sessions': 5}
    amounts, sales, distributions = {}, defaultdict(float), defaultdict(float)
    locked_child, fractional_claims = Counter(), defaultdict(float)
    cash = last_nav = float(rule['initial_usd'])
    paid = arrears = on_time = 0.
    unit = 1.
    pending, daily, orders, fills, rejected = {}, [], [], [], []
    blocked = None
    boundaries = _distribution_boundaries(market)
    for index, day in enumerate(dates):
        quotes = market.prices[day]
        if mutation and day == mutation[0]:
            quotes = {**quotes, mutation[1]: quotes[mutation[1]] * 1.2}
        bad = {key: row.event_status for key, row in market.actions[day].items()
               if key in amounts and (row.cash_failure or row.basis_failure)}
        for key in market.actions[day].keys() & (locked_child.keys() | fractional_claims.keys()):
            bad[key] = "corporate_action_on_unreleased_entitlement"
        grants = [(parent, event) for (ex, parent), event in market.spin_offs.items()
                  if ex == day and amounts.get(parent, 0.) > EPS]
        required_marks = (amounts.keys() | locked_child.keys() | fractional_claims.keys()
                          | {event.child for _, event in grants})
        missing = sorted(key for key in required_marks if not isfinite(quotes.get(key, 0.)) or quotes.get(key, 0.) <= 0)
        if bad or missing:
            blocked = {'date': str(day), 'unknown_events': bad, 'missing_marks': missing}
            break

        accrued = 0.
        for key in sorted(amounts.keys() & market.actions[day].keys()):
            row = market.actions[day][key]
            if row.split_ratio != 1:
                amounts[key] *= row.split_ratio
            if row.cash_usd:
                entitlement = row.cash_usd * amounts[key]
                distributions[market.distribution_release[day, key]] += entitlement
                accrued += entitlement
        whole_entitlement = new_fractional_units = 0.
        for parent, event in grants:
            exact = amounts[parent] * event.numerator / event.denominator
            new_whole = floor(exact + EPS)
            fraction = max(0., exact - new_whole)
            if new_whole:
                locked_child[event.child] += new_whole
            if fraction > EPS:
                fractional_claims[event.child] += fraction
                new_fractional_units += fraction
            whole_entitlement += new_whole
        locked_mark = sum(units * quotes[key] for key, units in locked_child.items())
        claims_mark = sum(units * quotes[key] for key, units in fractional_claims.items())

        settled_sale = sales.pop(day, 0.)
        settled_distribution = distributions.pop(day, 0.)
        cash += settled_sale + settled_distribution
        pre = (cash + sum(sales.values()) + sum(distributions.values())
               + sum(qty * quotes[key] for key, qty in amounts.items()) + locked_mark + claims_mark)
        arrears += schedule[index]
        payment = min(cash, arrears)
        paid += payment
        on_time += max(payment - (arrears - schedule[index]), 0.)
        arrears -= payment
        cash -= payment
        matched = pending.pop(index, None)
        daily_fees = turnover = 0.
        if matched:
            signal, batch, floor_cash = matched
            permitted = {}
            for key, order in batch.items():
                if (day, key) in market.valuation_only:
                    rejected.append((signal, day, key, "valuation_only"))
                elif any(signal < event_day <= day for event_day in boundaries.get(key, ())):
                    rejected.append((signal, day, key, "order_crosses_stock_distribution"))
                else:
                    permitted[key] = order
            executed, refusals = base.execute(day, permitted, amounts, cash - floor_cash - arrears, quotes,
                                              market, mode, whole, rule['fee'])
            for key, quantity, quote, fee in executed:
                notional = abs(quantity) * quote
                turnover += notional
                daily_fees += fee
                amounts[key] = amounts.get(key, 0.) + quantity
                assert amounts[key] >= -EPS
                if abs(amounts[key]) <= EPS:
                    amounts.pop(key)
                if quantity > 0:
                    cash -= notional + fee
                else:
                    sales[market.sale_release[day]] += notional - fee
                fills.append((signal, day, key, quantity, quote, fee))
            rejected.extend((signal, day, key, reason) for key, reason in refusals)
        positions = {key: qty * quotes[key] for key, qty in amounts.items()}
        shy = positions.get(FUND, 0.)
        equity = sum(value for key, value in positions.items() if key != FUND) + locked_mark
        future_sales, future_distributions = sum(sales.values()), sum(distributions.values())
        nav = cash + equity + shy + future_sales + future_distributions + claims_mark
        assert cash >= -2e-7 and abs(nav - (pre - payment - daily_fees)) < 2e-7
        assert abs(paid + arrears - schedule[:index + 1].sum()) < 2e-7
        unit *= (pre / last_nav) * (nav / (pre - payment))
        last_nav = nav

        lead = delay + market.sale_lag[day]
        reserve, _ = _reserve_at(index, lead, schedule, 'adaptive', reserve_config)
        fraction = float(base.dynamic_cushion.equity_fraction(np.array([nav]), paid, market.volatility[index],
                                                         market.reference, rule, dynamic)[0])
        if not pending and index + delay < len(dates):
            horizon = dates[min(index + lead, len(dates) - 1)]
            incoming = sum(value for deadline, value in sales.items() if deadline <= horizon)
            allocation_fraction = fraction
            investable = max(nav - reserve - arrears, 0.)
            if locked_mark and investable:
                # Apply the equity target to tradable units net of locked stock exposure.
                allocation_fraction = max(fraction - locked_mark / investable, 0.)
            batch = base.allocation_signal(day, market, basket, dynamic, amounts, quotes, cash, incoming, arrears,
                                           reserve, nav, allocation_fraction, whole, rule)
            if batch:
                pending[index + delay] = day, batch, reserve
                orders.extend((day, dates[index + delay], key, qty, limit) for key, (qty, limit) in batch.items())
        daily.append({'date': day, 'index': index, 'nav': nav, 'unit_nav': unit, 'cash': cash, 'equity': equity,
                      'shy': shy, 'unsettled_sales': future_sales, 'dividend_receivables': future_distributions,
                      'new_dividends': accrued, 'settled_sales': settled_sale, 'settled_dividends': settled_distribution,
                      'scheduled_today': schedule[index], 'paid_today': payment, 'paid': paid, 'paid_on_time': on_time,
                      'arrears': arrears, 'fees': daily_fees, 'turnover': turnover, 'reserve': reserve,
                      'equity_fraction': fraction, 'cushion': nav + paid - rule['initial_usd'] + rule['annual_loss_limit_usd'],
                      'equity_names': len(amounts.keys() | locked_child.keys()) - (FUND in amounts),
                      'spin_off_whole_entitlement_units': whole_entitlement,
                      'spin_off_fractional_units': new_fractional_units,
                      'spin_off_undelivered_equity_mark_usd': locked_mark,
                      'spin_off_cash_in_lieu_mark_usd': claims_mark})
    return pd.DataFrame(daily), orders, fills, rejected, blocked


def reconcile(market, rule, delay, mode, trace):
    daily, orders, fills, rejected, _ = trace
    orders_by_key = {(execution, key): (signal, qty, limit) for signal, execution, key, qty, limit in orders}
    assert len(orders_by_key) == len(orders)
    fills_by_day = defaultdict(list)
    for row in fills:
        fills_by_day[row[1]].append(row)
    rejects = {(execution, key) for _, execution, key, _ in rejected}
    assert len(rejects) == len(rejected)
    shares, locked_child = Counter(), Counter()
    fractional_claims = defaultdict(Decimal)
    sales, dividends = [], []
    buy_cost = paid = 0.
    max_error = 0.
    last_nav, unit = rule['initial_usd'], 1.
    session = {day: index for index, day in enumerate(market.dates)}
    for row in daily.itertuples(index=False):
        day = row.date
        observed_unpaid = 0.
        for key, event in market.actions[day].items():
            quantity = shares.get(key, 0.)
            if not quantity:
                continue
            assert not event.basis_failure and not event.cash_failure
            shares[key] *= event.split_ratio
            assert event.split_ratio == 1 or not event.cash_usd
            if event.cash_usd:
                value = quantity * event.cash_usd
                dividends.append((market.distribution_release[day, key], value))
                observed_unpaid += value
        whole_entitlement = 0
        fraction_units = Decimal(0)
        for (ex_day, parent), event in market.spin_offs.items():
            if day != ex_day:
                continue
            delivered = Decimal(str(shares[parent])) * event.numerator / event.denominator
            whole_units = int(delivered + Decimal(str(EPS)))
            fraction = delivered - whole_units
            if whole_units:
                locked_child[event.child] += whole_units
            if fraction > Decimal(str(EPS)):
                fractional_claims[event.child] += fraction
                fraction_units += fraction
            whole_entitlement += whole_units
        locked_mark = sum(units * market.prices[day][key] for key, units in locked_child.items())
        claims_mark = sum(float(units) * market.prices[day][key] for key, units in fractional_claims.items())
        available = (rule['initial_usd'] + sum(value for release, value in [*sales, *dividends] if release <= day)
                     - buy_cost - paid)
        paid += row.paid_today
        fees, turnover = [], []
        for signal, execution, key, qty, price, fee in fills_by_day[day]:
            order_signal, requested, limit = orders_by_key[execution, key]
            assert (execution, key) not in rejects
            assert signal == order_signal and session[execution] - session[signal] == delay
            assert price == market.prices[execution][key] and qty * requested > 0 and abs(qty) <= abs(requested) + EPS
            assert (execution, key) not in market.halts
            assert (execution, key) not in market.valuation_only
            assert not any(signal < ex_day <= execution and key in (parent, event.child)
                           for (ex_day, parent), event in market.spin_offs.items())
            if mode == 'confirmed_volume' or key == FUND:
                assert (execution, key) in market.volume
            assert (price <= limit + EPS if qty > 0 else price >= limit - EPS)
            assert abs(fee - abs(qty * price) * rule['fee']) < EPS
            shares[key] += qty
            assert shares[key] >= -EPS
            if qty > 0:
                buy_cost += qty * price + fee
            else:
                sales.append((market.sale_release[day], -qty * price - fee))
            fees.append(fee)
            turnover.append(abs(qty) * price)
        assets = {key: qty * market.prices[day][key] for key, qty in shares.items() if qty > EPS}
        outstanding_sales = sum(value for release, value in sales if release > day)
        outstanding_dividends = sum(value for release, value in dividends if release > day)
        cash = (rule['initial_usd'] + sum(value for release, value in [*sales, *dividends] if release <= day)
                - buy_cost - paid)
        nav = cash + sum(assets.values()) + outstanding_sales + outstanding_dividends + locked_mark + claims_mark
        pre = nav + row.paid_today + sum(fees)
        unit *= (pre / last_nav) * (nav / (pre - row.paid_today))
        last_nav = nav
        expected = [cash, nav, outstanding_sales, outstanding_dividends, sum(fees), sum(turnover), assets.get(FUND, 0.),
                    sum(value for key, value in assets.items() if key != FUND) + locked_mark, unit, observed_unpaid, paid,
                    whole_entitlement, float(fraction_units), locked_mark, claims_mark]
        actual = [row.cash, row.nav, row.unsettled_sales, row.dividend_receivables, row.fees, row.turnover,
                  row.shy, row.equity, row.unit_nav, row.new_dividends, row.paid,
                  row.spin_off_whole_entitlement_units, row.spin_off_fractional_units,
                  row.spin_off_undelivered_equity_mark_usd, row.spin_off_cash_in_lieu_mark_usd]
        max_error = max(max_error, float(np.max(np.abs(np.subtract(expected, actual)))))
        assert available + EPS >= row.paid_today
        assert max_error < 2e-6
    return max_error


