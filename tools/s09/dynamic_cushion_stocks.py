"""Paired fixed and cushion allocations on nominal S04 stocks and SHY."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import product
from math import ceil, floor, trunc
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import pyarrow

from tools.data_foundation import feature_release, s04_joint_2020_r5 as joint
from tools.s09 import dynamic_cushion, intramonth_guard, intramonth_guard_finra
from tools.s09.goals_policy import _reserve_at
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/goal_based_portfolio/dynamic_cushion_stocks'
PROTOCOL = OUT / 'protocol.json'
ADMISSIONS = ROOT / 'research/data_foundation/s02/admissions.parquet'
FUND = joint.funds.FUNDS['SHY']
EPS = 1e-9


@dataclass(frozen=True)
class Market:
    dates: tuple
    prices: dict
    actions: dict
    volume: set
    halts: set
    sale_release: dict
    sale_lag: dict
    distribution_release: dict
    volatility: np.ndarray
    reference: float
    rosters: dict


def load_market(rule):
    raw, witnesses = intramonth_guard.nominal_inputs()
    raw, witnesses = intramonth_guard_finra.extended_inputs(raw, witnesses)
    marks, actions, signals, clocks, releases, _, halts, volume, _, paths = raw
    calendar = pd.read_csv(joint.funds.CALENDAR, parse_dates=['date']).set_index('date')
    for col in ('close_at_utc', 'signal_at_utc', 'daily_bar_available_at_utc'):
        calendar[col] = pd.to_datetime(calendar[col], utc=True, format='mixed')
    origin, end = map(pd.Timestamp, (rule['origin'], rule['end']))
    assert end <= pd.Timestamp(rule['development_end'])
    days = tuple(calendar.loc[origin:end].index.date)
    assert len(days) == rule['sessions'] + 1 and days == tuple(day for day in clocks if days[0] <= day <= days[-1])
    for day, next_day in zip(days, days[1:]):
        stamp = calendar.at[pd.Timestamp(day), 'daily_bar_available_at_utc']
        assert clocks[day] < stamp < clocks[next_day]
        if day in signals:
            assert signals[day].signal_at_utc.between(stamp, clocks[next_day], inclusive='left').all()
    quotes = pd.read_csv(joint.funds.QUOTES, parse_dates=['date'])
    terms = pd.read_csv(joint.funds.TERMS, parse_dates=['ex_date', 'record_date', 'pay_date'])
    terms = terms.loc[terms.ex_date.between(origin, pd.Timestamp(joint.funds.END))]
    fund = joint.funds.fund_inputs('SHY', quotes, terms, calendar.loc[origin:str(joint.funds.END)], releases)
    marks = marks.loc[pd.IndexSlice[origin:end, :], joint.MARK].dropna()
    marks = pd.concat([marks, fund[0][joint.MARK].loc[:end]]).sort_index().rename('price').reset_index()
    assert not marks.duplicated(['date', 'security_id']).any() and marks.price.gt(0).all()
    prices = {day.date(): frame.set_index('security_id').price.to_dict() for day, frame in marks.groupby('date')}
    actions = {day: {**actions.get(day, {}), **fund[1].get(day, {})} for day in days}
    session_index = calendar.index
    distribution_release = {
        (day, key): session_index[session_index.searchsorted(pd.Timestamp(row.payable_on), side='right')].date()
        for day, entries in actions.items() for key, row in entries.items()
        if row.cash_usd and not row.cash_failure and not row.basis_failure
    }
    assert all(releases[day] > day for day in days)
    release_lags = {day: session_index.get_loc(pd.Timestamp(releases[day])) - session_index.get_loc(pd.Timestamp(day))
                    for day in days}

    admissions = pd.read_parquet(ADMISSIONS, columns=['signal_date', 'security_id'], filters=[
        ('signal_date', '>=', origin), ('signal_date', '<=', end)])
    allowed = pd.MultiIndex.from_frame(admissions).difference(feature_release.quarantine(feature_release.ADMISSION_QUARANTINES))
    monthly = {}
    for day, frame in signals.items():
        if day not in prices:
            continue
        keys = pd.MultiIndex.from_frame(frame[['signal_date', 'security_id']])
        frame = frame.loc[keys.isin(allowed)]
        monthly[day] = frame.set_index('security_id', verify_integrity=True)
        # This is the known same-day price, available before the next session.
        prices[day].update(frame.set_index('security_id').close_nominal_candidate_usd.to_dict())
    assert days[0] in monthly and sorted(monthly) == list(monthly)

    rosters = {}
    for index, day in enumerate(days[:-1]):
        if day in monthly:
            roster = monthly[day]
            anchor = day
        if index % rule['trade_spacing'] != 0:
            continue
        current = roster.loc[roster.index.isin(prices[day])].reset_index()
        failed = {key for key, row in actions[day].items() if row.cash_failure or row.basis_failure}
        current = current.loc[~current.security_id.isin(failed)]
        rosters[day] = (anchor, len(roster), {
            basket: tuple(current.sort_values(config['order']).security_id.iloc[:config['limit']])
            for basket, config in rule['baskets'].items()
        })
        assert all(rosters[day][2].values()) and anchor <= day
    history = calendar.loc[:end, 'adjusted_close']
    risk_returns = np.log(history).diff()
    vol_history = risk_returns.loc[:origin].tail(rule['reference_volatility_sessions'])
    assert len(vol_history) == rule['reference_volatility_sessions'] and vol_history.notna().all()
    reference = float(vol_history.std(ddof=1))
    volatility = risk_returns.rolling(rule['volatility_window']).std(ddof=1).loc[origin:end].to_numpy(copy=True)
    volatility[0] = reference
    assert reference > 0 and np.isfinite(volatility).all()
    study_files, stage_code = joint.stage_receipts(paths)
    input_paths = [ROOT / f['path'] for f in study_files]
    input_paths += [ADMISSIONS, *feature_release.ADMISSION_QUARANTINES, *witnesses, PROTOCOL,
                    ROOT / rule['parent_protocol']]
    code_paths = [ROOT / f['path'] for f in stage_code]
    code_paths += [Path(module.__file__) for module in (dynamic_cushion, intramonth_guard, intramonth_guard_finra)]
    market = Market(days, prices, actions, volume | fund[7], halts, releases, release_lags, distribution_release,
                    volatility, reference, rosters)
    return market, [file_info(path) for path in dict.fromkeys(input_paths)], [
        file_info(path) for path in dict.fromkeys([Path(__file__), *code_paths])]


def size_orders(desired, quotes, whole, available, rule):
    fee, band = rule['fee'], rule['price_limit']
    orders = {}
    for key, quantity in sorted(desired.items()):
        if abs(quantity) <= EPS:
            continue
        limit = quotes[key] * (1 + band if quantity > 0 else 1 - band)
        if whole:
            limit = (floor(limit * 100 + EPS) if quantity > 0 else ceil(limit * 100 - EPS)) / 100
        orders[key] = (quantity, limit)
    reserve = sum(units * limit * (1 + fee) for units, limit in orders.values() if units > 0)
    scale = min(1., max(available, 0.) / reserve) if reserve else 1.
    scaled = {key: ((floor(units * scale + EPS) if whole else units * scale) if units > 0 else units, limit)
              for key, (units, limit) in orders.items()}
    return {key: (units, limit) for key, (units, limit) in scaled.items() if abs(units) > EPS}


def allocation_signal(day, market, basket, dynamic, amounts, quotes, cash, incoming, arrears, reserve,
                      nav, target, whole, rule):
    values = {key: shares * quotes[key] for key, shares in amounts.items()}
    investable = max(nav - reserve - arrears, 0.)
    equity_target = investable * target
    if day in market.rosters:
        selected = market.rosters[day][2][basket]
        target_values = dict.fromkeys(selected, equity_target / len(selected))
        target_values[FUND] = investable * rule['defense_weight']
        targets = {key: value / quotes[key] for key, value in target_values.items()}
    else:
        equity_value = sum(value for key, value in values.items() if key != FUND)
        trim = min(equity_value, max(equity_value - equity_target, 0.)) if dynamic else 0.
        hold_ratio = 1 - trim / equity_value if equity_value else 1.
        net = 1 - rule['fee']
        shortage = max(reserve + arrears - cash - incoming - trim * net, 0.)
        remaining = (sum(values.values()) - trim) * net
        retention = 1 - min(1., shortage / remaining) if remaining > 0 else 1.
        targets = {key: quantity * retention * (hold_ratio if key != FUND else 1.)
                   for key, quantity in amounts.items()}
    if whole and day in market.rosters:
        targets = {key: floor(value + EPS) for key, value in targets.items()}
    desired = {key: targets.get(key, 0.) - amounts.get(key, 0.) for key in sorted(amounts.keys() | targets.keys())}
    if whole and day not in market.rosters:
        desired = {key: trunc(quantity) for key, quantity in desired.items()}
    return size_orders(desired, quotes, whole, cash - reserve - arrears, rule)


def execute(day, order, amounts, cash, quotes, market, mode, whole, fee_rate):
    accepted, refused = {}, []
    for key, (size, limit) in order.items():
        row = market.actions[day].get(key)
        quote = quotes.get(key)
        reason = None
        if (day, key) in market.halts:
            reason = 'known_halt'
        elif (mode == 'confirmed_volume' or key == FUND) and (day, key) not in market.volume:
            reason = 'missing_independent_volume'
        elif quote is None or (row and (row.cash_failure or row.basis_failure or row.split_ratio != 1)):
            reason = 'missing_mark_or_event'
        elif (size > 0 and quote > limit + EPS) or (size < 0 and quote < limit - EPS):
            reason = 'price_limit'
        if reason:
            refused.append((key, reason))
        else:
            accepted[key] = (size if size > 0 else max(size, -amounts.get(key, 0.)), quote)
    demand = sum(size * quote * (1 + fee_rate) for size, quote in accepted.values() if size > 0)
    scale = min(1., max(cash, 0.) / demand) if demand else 1.
    fills = []
    for key, (size, quote) in accepted.items():
        quantity = (floor(size * scale + EPS) if whole else size * scale) if size > 0 else size
        if abs(quantity) > EPS:
            fills.append((key, quantity, quote, abs(quantity) * quote * fee_rate))
        elif size > 0:
            refused.append((key, 'insufficient_spendable_cash'))
    return fills, refused


def replay(market, rule, basket, delay, mode, dynamic, *, mutation=None):
    dates = market.dates
    whole = rule['baskets'][basket]['whole_shares']
    schedule = dynamic_cushion.payout_schedule(rule)
    reserve_config = {'fixed_reserve_usd': 2 * rule['monthly_payment_usd'],
                      'rebalance_sessions': rule['trade_spacing'], 'adaptive_extra_sessions': 5}
    amounts, sales, distributions = {}, defaultdict(float), defaultdict(float)
    cash = last_nav = float(rule['initial_usd'])
    paid = arrears = on_time = 0.
    unit = 1.
    pending, daily, orders, fills, rejected = {}, [], [], [], []
    blocked = None
    for index, day in enumerate(dates):
        quotes = market.prices[day]
        if mutation and day == mutation[0]:
            quotes = {**quotes, mutation[1]: quotes[mutation[1]] * 1.2}
        bad = [key for key, row in market.actions[day].items()
               if key in amounts and (row.cash_failure or row.basis_failure)]
        missing = sorted(amounts.keys() - quotes.keys())
        if bad or missing:
            blocked = {'date': str(day), 'unknown_events': {key: market.actions[day][key].event_status for key in bad},
                       'missing_marks': missing}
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
        settled_sale = sales.pop(day, 0.)
        settled_distribution = distributions.pop(day, 0.)
        cash += settled_sale + settled_distribution
        pre = cash + sum(sales.values()) + sum(distributions.values()) + sum(qty * quotes[key] for key, qty in amounts.items())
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
            executed, refusals = execute(day, batch, amounts, cash - floor_cash - arrears, quotes,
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
        equity = sum(value for key, value in positions.items() if key != FUND)
        future_sales, future_distributions = sum(sales.values()), sum(distributions.values())
        nav = cash + equity + shy + future_sales + future_distributions
        assert cash >= -2e-7 and abs(nav - (pre - payment - daily_fees)) < 2e-7
        assert abs(paid + arrears - schedule[:index + 1].sum()) < 2e-7
        unit *= (pre / last_nav) * (nav / (pre - payment))
        last_nav = nav

        lead = delay + market.sale_lag[day]
        reserve, _ = _reserve_at(index, lead, schedule, 'adaptive', reserve_config)
        fraction = float(dynamic_cushion.equity_fraction(np.array([nav]), paid, market.volatility[index],
                                                         market.reference, rule, dynamic)[0])
        if not pending and index + delay < len(dates):
            horizon = dates[min(index + lead, len(dates) - 1)]
            incoming = sum(value for deadline, value in sales.items() if deadline <= horizon)
            batch = allocation_signal(day, market, basket, dynamic, amounts, quotes, cash, incoming, arrears,
                                      reserve, nav, fraction, whole, rule)
            if batch:
                pending[index + delay] = day, batch, reserve
                orders.extend((day, dates[index + delay], key, qty, limit) for key, (qty, limit) in batch.items())
        daily.append({'date': day, 'index': index, 'nav': nav, 'unit_nav': unit, 'cash': cash, 'equity': equity,
                      'shy': shy, 'unsettled_sales': future_sales, 'dividend_receivables': future_distributions,
                      'new_dividends': accrued, 'settled_sales': settled_sale, 'settled_dividends': settled_distribution,
                      'scheduled_today': schedule[index], 'paid_today': payment, 'paid': paid, 'paid_on_time': on_time,
                      'arrears': arrears, 'fees': daily_fees, 'turnover': turnover, 'reserve': reserve,
                      'equity_fraction': fraction, 'cushion': nav + paid - rule['initial_usd'] + rule['annual_loss_limit_usd'],
                      'equity_names': len(amounts) - (FUND in amounts)})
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
    shares = Counter()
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
        nav = cash + sum(assets.values()) + outstanding_sales + outstanding_dividends
        pre = nav + row.paid_today + sum(fees)
        unit *= (pre / last_nav) * (nav / (pre - row.paid_today))
        last_nav = nav
        expected = [cash, nav, outstanding_sales, outstanding_dividends, sum(fees), sum(turnover), assets.get(FUND, 0.),
                    sum(value for key, value in assets.items() if key != FUND), unit, observed_unpaid, paid]
        actual = [row.cash, row.nav, row.unsettled_sales, row.dividend_receivables, row.fees, row.turnover,
                  row.shy, row.equity, row.unit_nav, row.new_dividends, row.paid]
        max_error = max(max_error, float(np.max(np.abs(np.subtract(expected, actual)))))
        assert available + EPS >= row.paid_today
        assert max_error < 2e-6
    return max_error


def summarize(trace, lengths, basket, mode, delay, dynamic, rule, check_error):
    daily, orders, fills, rejected, blocked = trace
    paired = daily.iloc[:lengths]
    last = paired.iloc[-1]
    through = lambda records: [row for row in records if row[1] <= last.date]
    paired_fills = through(fills)
    paired_refused = through(rejected)
    exposure = paired.equity.div(paired.nav).mul(100)
    return {'basket': basket, 'execution': mode, 'lag': delay, 'policy': 'dynamic' if dynamic else 'fixed',
            'verified_marks': len(daily), 'paired_marks': lengths, 'paired_end': str(last.date),
            'paired_full_year': lengths == rule['sessions'] + 1, 'last_nav_usd': last.nav,
            'goal_shortfall_usd': max(rule['terminal_goal_usd'] - last.nav + last.arrears, 0.),
            'net_of_paid_loss_usd': rule['initial_usd'] - last.nav - last.paid,
            'max_flow_adjusted_drawdown_pct': 100 * paired.unit_nav.div(paired.unit_nav.cummax()).rsub(1).max(),
            'scheduled_usd': paired.scheduled_today.sum(), 'paid_usd': last.paid, 'paid_on_time_usd': last.paid_on_time,
            'max_arrears_usd': paired.arrears.max(), 'fees_usd': paired.fees.sum(), 'turnover_usd': paired.turnover.sum(),
            'buy_or_sell_fills': len(paired_fills), 'stock_keys_filled': len({row[2] for row in paired_fills if row[2] != FUND}),
            'max_equity_names_held': int(paired.equity_names.max()), 'mean_nav_in_equity_pct': exposure.mean(),
            'max_nav_in_equity_pct': exposure.max(), 'refused': len(paired_refused),
            'missing_volume_refusals': sum(row[3] == 'missing_independent_volume' for row in paired_refused),
            'limit_refusals': sum(row[3] == 'price_limit' for row in paired_refused),
            'negative_cushion_sessions': int(paired.cushion.lt(0).sum()),
            'current_unsettled_sales_usd': last.unsettled_sales, 'unpaid_dividend_rights_usd': last.dividend_receivables,
            'stop': blocked, 'independent_max_accounting_error_usd': check_error}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Check results against the saved replay')
    args = parser.parse_args()
    started = datetime.now(timezone.utc).isoformat()
    rule = load_json(PROTOCOL)
    market, input_hashes, code_hashes = load_market(rule)
    summary, daily_rows, orders, fills, refusals = [], [], [], [], []
    coverage = [{'signal_date': day, 'membership_date': anchor, 's02_s04_rows': eligible, 'basket': basket,
                 'selected': len(keys), 'security_ids': '|'.join(keys)}
                for day, (anchor, eligible, baskets) in market.rosters.items() for basket, keys in baskets.items()]
    mutation = None
    for basket, mode, delay in product(rule['baskets'], rule['execution_modes'], rule['delay_sessions']):
        paired = [replay(market, rule, basket, delay, mode, dynamic) for dynamic in (False, True)]
        assert paired[0][1][0] == paired[1][1][0]
        lengths = min(len(trace[0]) for trace in paired)
        print(basket, mode, delay, 'common', lengths, flush=True)
        for dynamic, trace in zip((False, True), paired):
            label = (basket, mode, delay, 'dynamic' if dynamic else 'fixed')
            check_error = reconcile(market, rule, delay, mode, trace)
            summary.append(summarize(trace, lengths, basket, mode, delay, dynamic, rule, check_error))
            daily_rows.append(trace[0].assign(**dict(zip(('basket', 'execution', 'lag', 'policy'), label))))
            orders.extend((*label, *row) for row in trace[1])
            fills.extend((*label, *row) for row in trace[2])
            refusals.extend((*label, *row) for row in trace[3])
            if mutation is None and not dynamic and lengths == len(market.dates) and mode == 'confirmed_volume':
                signal, when, key, *_ = next(row for row in trace[2] if row[2] == FUND)
                changed = replay(market, rule, basket, delay, mode, dynamic, mutation=(when, key))
                assert [row for row in trace[1] if row[0] < when] == [row for row in changed[1] if row[0] < when]
                assert not [row for row in changed[2] if row[:3] == (signal, when, key)]
                mutation = {'basket': basket, 'lag': delay, 'signal': str(signal), 'execution': str(when),
                            'changed_key': key, 'earlier_orders_identical': True, 'original_fill_canceled': True}
    assert mutation is not None
    keys = ['basket', 'execution', 'lag', 'policy']
    tables = {'summary.csv': pd.DataFrame([{**row, 'stop': row['stop']['date'] if row['stop'] else ''} for row in summary]),
              'daily.csv': pd.concat(daily_rows, ignore_index=True), 'coverage.csv': pd.DataFrame(coverage),
              'orders.csv': pd.DataFrame(orders, columns=[*keys, 'signal_date', 'execution_date', 'security_id', 'quantity', 'limit_usd']),
              'fills.csv': pd.DataFrame(fills, columns=[*keys, 'signal_date', 'execution_date', 'security_id', 'quantity', 'price_usd', 'fees_usd']),
              'refused.csv': pd.DataFrame(refusals, columns=[*keys, 'signal_date', 'execution_date', 'security_id', 'reason'])}
    for name, frame in tables.items():
        content = frame.to_csv(index=False, lineterminator='\n', float_format='%.10f')
        path = OUT / name
        if args.check:
            assert path.read_text(encoding='utf-8') == content, name
        else:
            path.write_text(content, encoding='utf-8', newline='\n')
    report = {'run_id': rule['id'], 'configuration': rule, 'data_period': [rule['origin'], rule['end']],
              'planned_marks': len(market.dates), 'closed_positions_at_end': False, 'reserved_outcomes_read': False,
              'inputs': input_hashes, 'code': code_hashes, 'outputs': [file_info(OUT / name) for name in tables],
              'future_execution_price_mutation': mutation, 'reference_daily_volatility': market.reference,
              'coverage': {'signal_min': min(row['selected'] for row in coverage if row['basket'] == 'all_fractional'),
                           'signal_max': max(row['selected'] for row in coverage if row['basket'] == 'all_fractional'),
                           'stock_executability_days_with_volume': len({day for day, key in market.volume
                                                                        if day in market.dates and key != FUND})},
              'environment': {'python': platform.python_version(), 'pandas': pd.__version__, 'numpy': np.__version__,
                              'pyarrow': pyarrow.__version__}, 'summary': summary}
    if args.check:
        saved = load_json(OUT / 'result.json')
        assert report == {key: value for key, value in saved.items() if key not in ('started_at', 'ended_at')}
        print('Verified saved outputs, hashes, independent NAV and future-price mutation', flush=True)
    else:
        save_json(OUT / 'result.json', {**report, 'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat()})


if __name__ == '__main__':
    main()
