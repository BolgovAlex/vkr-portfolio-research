"""Independently reconcile a capped replay using signed amounts and cash balances.

S04 reconciliation at 9ecb0bc supplies the uncapped control. This routine
repeats capacity checks without sharing the execution loop.
"""

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D

import pandas as pd

from tools.data_foundation import s04_joint_2020_r5_verify as legacy


def reconcile(case, plan, inputs, trace, fund_ids, *, mutation=None, execution_caps=None):
    summary, expected_orders, expected_fills, expected_daily = trace
    marks, actions, signals, clocks, releases, _, halts, trading, _, _ = inputs
    initial = D(plan['initial_capital_usd'])
    fee_rate = D(plan['commission_bps_per_side']) / 10000
    available = dict(execution_caps or {})
    balance = initial
    peak, drawdown, nav_error = initial, D(0), D(0)
    withheld = defaultdict(D)
    claims, units = {}, {}
    orders, fills, reconciled = [], [], []
    fill_order_numbers = []
    verified_orders = ()
    refused = Counter()
    gross_distributions, commission, notional = D(0), D(0), D(0)
    released_claims = 0
    stop = None
    peak_date = date.fromisoformat(plan['first_session'])
    peak_trough = (peak_date, peak_date)
    for day in clocks:
        withheld.pop(day, None)
        events = actions.get(day, {})
        for key in sorted(units.keys() & events.keys()):
            event = events[key]
            if event.basis_failure or event.cash_failure:
                stop = (day, key, event.event_status)
                break
            assert event.split_ratio == 1 or not event.cash_usd
            units[key] *= D(str(event.split_ratio))
            if event.cash_usd:
                claims[(key, day)] = (event.payable_on.date(), units[key] * D(str(event.cash_usd)))
        if stop:
            break
        current_marks = marks.loc[pd.Timestamp(day)] if pd.Timestamp(day) in marks.index.levels[0] else None
        raw = {} if current_marks is None else current_marks.nominal_close_candidate_usd.dropna().to_dict()
        if mutation and day == mutation[0] and mutation[1] in raw:
            raw[mutation[1]] = raw[mutation[1]] * 1.2
        closing = {key: D(str(price)) for key, price in raw.items()}
        missing = units.keys() - closing.keys()
        if missing:
            key = min(missing)
            reason = 'missing_fresh_close'
            if current_marks is not None and key in current_marks.index:
                reason = current_marks.at[key, 'quote_status']
            stop = (day, key, reason)
            break
        for order_number, (key, size, limit) in enumerate(verified_orders, start=1):
            event = events.get(key)
            price = closing.get(key)
            if (day, key) in halts:
                refused['source_halt_at_close'] += 1
                continue
            if (day, key) not in trading:
                refused['no_independent_positive_volume_on_session'] += 1
                continue
            if price is None or (event and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                refused['unknown_price_or_event'] += 1
                continue
            assert price > 0
            if (size > 0 and price > limit) or (size < 0 and price < limit):
                refused['outside_presubmitted_limit'] += 1
                continue
            remaining = available.get((day, key))
            if remaining is not None:
                magnitude = min(abs(size), remaining)
                if not magnitude:
                    refused['auction_capacity_exhausted'] += 1
                    continue
                size = D(magnitude) if size > 0 else -D(magnitude)
            transaction = size * price
            cost = abs(transaction) * fee_rate
            if size > 0 and transaction + cost > balance - sum(withheld.values()):
                refused['insufficient_settled_cash'] += 1
                continue
            shares = units.get(key, D(0)) + size
            assert shares >= 0 and shares == int(shares)
            if shares:
                units[key] = shares
            else:
                units.pop(key, None)
            balance -= transaction + cost
            if size < 0:
                assert releases[day] > day
                withheld[releases[day]] += -transaction - cost
            if remaining is not None:
                available[day, key] = remaining - int(abs(size))
            fills.append((day, key, size, price, cost))
            fill_order_numbers.append(order_number)
            commission += cost
            notional += abs(transaction)
        verified_orders = ()
        for key in [key for key, (pay, _) in claims.items() if pay <= day]:
            _, amount = claims.pop(key)
            balance += amount
            gross_distributions += amount
            released_claims += 1
        dividends = sum((amount for _, amount in claims.values()), D(0))
        unsettled = sum(withheld.values(), D(0))
        shares_value = sum((quantity * closing[key] for key, quantity in units.items()), D(0))
        nav = balance + shares_value + dividends
        settled_cash = balance - unsettled
        reported_day, reported_nav, reported_positions, reported_claims = expected_daily[len(reconciled)]
        assert (day, len(units), len(claims)) == (reported_day, reported_positions, reported_claims)
        nav_error = max(nav_error, abs(nav - reported_nav))
        assert nav > 0 and settled_cash >= 0 and nav_error < D('1e-22')
        if nav > peak:
            peak, peak_date = nav, day
        current_drawdown = 1 - nav / peak
        if current_drawdown > drawdown:
            drawdown, peak_trough = current_drawdown, (peak_date, day)
        reconciled.append({'date': day, 'nav_usd': nav, 'settled_cash_usd': settled_cash,
                           'unsettled_sales_usd': unsettled, 'dividend_receivables_usd': dividends,
                           'marked_positions_usd': shares_value, 'position_count': len(units),
                           'receivable_count': len(claims), 'drawdown': current_drawdown})
        if day in signals:
            signal = signals[day]
            verified_orders = legacy.recalculate_orders(case, plan, signal, units, closing, nav, settled_cash, fund_ids, fee_rate)
            orders.append((day, len(signal), verified_orders))
    assert len(reconciled) == len(expected_daily) == summary['daily_marks']
    assert orders == expected_orders and fills == expected_fills and dict(refused) == summary['refusals']
    assert fill_order_numbers == summary['fill_order_numbers']
    assert commission == D(summary['total_fees_usd'])
    if stop:
        assert (stop[0].isoformat(), *stop[1:]) == tuple(summary['unknown'][key] for key in ('day', 'key', 'reason'))
    else:
        assert summary['unknown'] is None and not verified_orders
    return ({'independent_daily_nav_marks': len(reconciled), 'independent_signal_batches': len(orders),
             'independent_fills': len(fills), 'maximum_nav_error_usd': str(nav_error),
             'terminal_nav_usd': str(nav), 'net_return': str(nav / initial - 1),
             'maximum_drawdown': str(drawdown), 'drawdown_peak_date': str(peak_trough[0]),
             'drawdown_trough_date': str(peak_trough[1]), 'traded_notional_usd': str(notional),
             'fees_usd': str(commission), 'released_dividend_claims': released_claims,
             'gross_distributions_usd': str(gross_distributions), 'ending_receivables_usd': str(dividends),
             'ending_unsettled_sales_usd': str(unsettled)}, reconciled)
