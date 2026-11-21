"""Prepare fixed-origin dated market paths for the goal-based portfolio pilot."""

from argparse import ArgumentParser
from dataclasses import dataclass
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

from tools import s06_scenarios
from tools.data_foundation.feature_release import ADMISSION_QUARANTINES, OUTCOME_QUARANTINES, quarantine
from tools.s09 import conditional_path_2020, intramonth_guard, intramonth_guard_finra
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json
from threadpoolctl import threadpool_limits


OUT = ROOT / 'research/goal_based_portfolio/experiment01'
PROTOCOL = OUT / 'historical_protocol.json'
POLICY_PROTOCOL = OUT / 'protocol.json'
MARK = conditional_path_2020.joint.MARK


@dataclass(frozen=True)
class HistoricalPath:
    dates: pd.DatetimeIndex
    names: tuple[str, ...]
    tickers: tuple[str, ...]
    prices: np.ndarray
    tradable: np.ndarray
    splits: np.ndarray
    dividends: np.ndarray
    dividend_pay_day: np.ndarray
    sale_pay_day: np.ndarray
    origin_history: np.ndarray


def origin_basket(day, signals, roster, adjusted, denied, protocol):
    origin = signals[day.date()]
    members = roster.loc[roster.signal_date.eq(day), ['security_id', 'provider_ticker']]
    keys = pd.MultiIndex.from_frame(origin[['signal_date', 'security_id']])
    origin = origin.loc[~keys.isin(denied)]
    # Passing only the prefix makes the first decision independent of any future row.
    known = adjusted.loc[:day]
    names, history = conditional_path_2020.past_roster(
        origin, members, known, day.date(), protocol['history_sessions'], 'low_volatility',
        protocol['name_count'],
    )
    tickers = tuple(members.set_index('security_id').loc[list(names), 'provider_ticker'])
    assert not set(names) & set(denied[denied.get_level_values('signal_date') == day].get_level_values('security_id'))
    np.testing.assert_array_equal(history, known.loc[:, list(tickers)].tail(protocol['history_sessions']))
    return names, tickers


def nominal_marks(marks, origin, dates, names):
    names = list(names)
    index = pd.MultiIndex.from_product([dates, names], names=marks.index.names)
    wide = marks[MARK].reindex(index).to_numpy(dtype=float).reshape(len(dates), len(names))
    # Positions start at zero. The published origin mark is the reference seen when
    # submitting the first next-close order, even if a different snapshot has that day.
    wide[0] = origin.set_index('security_id').loc[names, 'close_nominal_candidate_usd']
    return wide


def collect_events(dates, payment_calendar, actions, names):
    index = {key: position for position, key in enumerate(names)}
    unresolved, recorded = [], []
    dividend = np.zeros((len(dates), len(names)))
    split = np.ones_like(dividend)
    pay_day = np.broadcast_to(np.arange(len(dates))[:, None], dividend.shape).copy()
    for row, day in enumerate(dates.date[1:], 1):
        for key, action in actions.get(day, {}).items():
            if key not in index:
                continue
            col = index[key]
            if action.basis_failure or action.cash_failure:
                unresolved.append({'date': str(day), 'security_id': key, 'reason': action.event_status})
                continue
            if action.split_ratio != 1:
                assert not action.cash_usd and action.split_ratio > 0
                split[row, col] = action.split_ratio
                recorded.append({'date': str(day), 'security_id': key, 'type': 'split',
                                 'ratio': action.split_ratio})
            elif action.cash_usd:
                payable = pd.Timestamp(action.payable_on)
                assert pd.notna(payable) and payable.date() >= day and action.cash_usd > 0
                dividend[row, col] = action.cash_usd
                # Existing nominal S04 releases dividend cash after trading on
                # payment day. The first spendable session is therefore later.
                pay_day[row, col] = payment_calendar.searchsorted(payable, side='right')
                recorded.append({'date': str(day), 'security_id': key, 'type': 'dividend',
                                 'amount_per_share_usd': action.cash_usd, 'payable_date': str(payable.date()),
                                 'available_day_index': int(pay_day[row, col])})
    return split, dividend, pay_day, unresolved, recorded


def coverage(values, dates, identifiers, invalid_rows=()):
    missing = ~np.isfinite(values) | (values <= 0)
    broken = missing.any(axis=1)
    broken[list(invalid_rows)] = True
    first = np.flatnonzero(broken)
    complete = int(first[0]) if len(first) else len(dates)
    return {'marks': len(dates), 'complete_prefix_marks': complete,
            'last_complete_prefix_date': str(dates[complete - 1].date()) if complete else None,
            'first_incomplete_date': str(dates[complete].date()) if complete < len(dates) else None,
            'missing_marks': {name: int(count) for name, count in zip(identifiers, missing.sum(axis=0)) if count},
            'missing_mark_cells': int(missing.sum())}


def origin_history(dates, tickers, adjusted, calendar, clocks, size):
    signal = dates[0]
    row = calendar.loc[signal]
    known = adjusted.loc[:signal, list(tickers)].tail(size)
    assert row.is_month_end and len(known) == size and known.index[-1] == signal
    # Close and the usable publication clock are distinct in the frozen calendar.
    cutoff = row.signal_at_utc
    assert calendar.loc[known.index, 'daily_bar_available_at_utc'].le(cutoff).all()
    assert clocks[signal.date()] < cutoff < clocks[dates[1].date()]
    window = np.ascontiguousarray(known.to_numpy(dtype=float))
    assert np.isfinite(window).all() and (window > 0).all()
    return window


def load_history(protocol_path=PROTOCOL):
    protocol = load_json(protocol_path)
    rule = load_json(s06_scenarios.PROTOCOL)
    assert protocol['development_end'] == rule['development_end']
    calendar, roster, adjusted, analytical_files = s06_scenarios.load_frozen_inputs(rule)
    raw, witnesses = intramonth_guard.nominal_inputs()
    raw, witnesses = intramonth_guard_finra.extended_inputs(raw, witnesses)
    marks, actions, signals, clocks, releases, _, halts, trade_keys, _, files = raw
    banned = quarantine(ADMISSION_QUARANTINES)
    uncertain = quarantine(OUTCOME_QUARANTINES)
    windows = [protocol['nominal_window'], *protocol['longer_diagnostics']]
    baskets = {window['origin']: origin_basket(pd.Timestamp(window['origin']), signals, roster,
                                               adjusted, banned, protocol) for window in windows}
    inventory = []
    for pos, window in enumerate(windows):
        origin, end = map(pd.Timestamp, (window['origin'], window['end']))
        assert origin <= end <= pd.Timestamp(protocol['development_end'])
        dates = calendar.loc[origin:end].index
        assert dates[0] == origin and dates[-1] == end
        assert dates.equals(pd.DatetimeIndex([day for day in clocks if origin.date() <= day <= end.date()]))
        names, tickers = baskets[window['origin']]
        prices = nominal_marks(marks, signals[origin.date()], dates, names)
        payment_calendar = calendar.loc[origin:].index
        splits, dividends, dividend_pay_day, unresolved, events = collect_events(dates, payment_calendar, actions, names)
        invalid_days = {row['date'] for row in unresolved}
        nominal = coverage(prices, dates, names, np.flatnonzero(dates.isin(pd.to_datetime(list(invalid_days)))))
        proxy = coverage(adjusted.loc[dates, list(tickers)].to_numpy(), dates, tickers)
        affected = uncertain[
            uncertain.get_level_values('signal_date').isin(dates[:-1])
            & uncertain.get_level_values('security_id').isin(names)
        ]
        proxy['quarantined_outcome_intervals'] = [{'signal_date': str(day.date()), 'security_id': key}
                                                  for day, key in affected]
        tradable = np.array([[(day, key) in trade_keys and (day, key) not in halts for key in names]
                             for day in dates.date])
        # Initial marks support decision and valuation only; split-date quantities
        # are posted before a session starts and S04 blocks pre-submitted lots.
        tradable[0] = False
        tradable &= np.isfinite(prices) & (prices > 0) & (splits == 1)
        nominal.update({'unresolved_events': unresolved, 'observed_dividends': int((dividends > 0).sum()),
                        'observed_splits': int((splits != 1).sum()),
                        'conditional_execution_security_sessions': int(tradable.sum()),
                        'conditional_execution_sessions_any_name': int(tradable.any(axis=1).sum()),
                        'conditional_execution_sessions_all_names': int(tradable.all(axis=1).sum())})
        inventory.append({**window, 'basket': [{'rank': rank, 'security_id': key, 'ticker': ticker}
                                                for rank, (key, ticker) in enumerate(zip(names, tickers), 1)],
                          'nominal': nominal, 'adjusted_archive': proxy})
        if pos:
            continue

        assert len(dates) == window['sessions_after_origin'] + 1
        stop = nominal['complete_prefix_marks']
        replay_dates = dates[:stop]
        sale_pay_day = np.array([payment_calendar.searchsorted(pd.Timestamp(releases[day]), side='left')
                                 for day in replay_dates.date])
        assert (sale_pay_day[1:] > np.arange(1, stop)).all()
        history = origin_history(dates, tickers, adjusted, calendar, clocks, protocol['history_sessions'])
        path = HistoricalPath(replay_dates, names, tickers, prices[:stop], tradable[:stop], splits[:stop],
                              dividends[:stop], dividend_pay_day[:stop], sale_pay_day, history)
        inventory[0]['dated_events'] = events
        inventory[0]['history_origin'] = str(replay_dates[0].date())

    stock_stage = conditional_path_2020.joint.stage_receipts(files)
    inputs = dict.fromkeys(ROOT / entry['path'] for entry in [*analytical_files, *stock_stage[0], *stock_stage[1]])
    inputs.update(dict.fromkeys([*witnesses, *ADMISSION_QUARANTINES, *OUTCOME_QUARANTINES,
                                  protocol_path, s06_scenarios.PROTOCOL]))
    receipt = {'id': protocol['id'], 'windows': inventory, 'inputs': [file_info(path) for path in inputs],
               'code': [file_info(Path(module.__file__)) for module in
                        (conditional_path_2020, intramonth_guard, intramonth_guard_finra, s06_scenarios)],
               'adapter': file_info(Path(__file__))}
    return path, receipt


def reconcile(trace, payments, path, config):
    def equal(left, right):
        np.testing.assert_allclose(left, right, atol=2e-6, rtol=0.)

    cash = (config['initial_usd'] + np.cumsum(trace['settled_sales'] + trace['settled_dividends']
                                             - trace['paid_today'] - trace['purchase_notional'] *
                                             (1 + config['commission_per_side'])))
    sale_claims = trace['sale_notional'] * (1 - config['commission_per_side'])
    expected_settled = np.bincount(path.sale_pay_day, weights=sale_claims, minlength=len(path.dates))[:len(path.dates)]
    receivables = np.cumsum(sale_claims + trace['new_dividends'] - expected_settled - trace['settled_dividends'])
    arrears = np.cumsum(payments - trace['paid_today'])
    turnover = trace['sale_notional'] + trace['purchase_notional']
    equal(trace['cash'], cash)
    equal(trace['nav'], cash + receivables + trace['marked_assets'])
    equal(trace['receivables'], receivables)
    equal(trace['settled_sales'], expected_settled)
    equal(trace['arrears'], arrears)
    equal(trace['turnover_today'], turnover)
    equal(trace['fees_today'], turnover * config['commission_per_side'])
    equal(turnover[~path.tradable.any(axis=1)], 0)
    prior_cash = np.r_[config['initial_usd'], cash[:-1]]
    prior_arrears = np.r_[0., arrears[:-1]]
    equal(trace['paid_today'], np.minimum(prior_cash + expected_settled + trace['settled_dividends'],
                                          prior_arrears + payments))
    return np.maximum(trace['paid_today'] - prior_arrears, 0.)


def replay_history(path, config, *, prices=None):
    from tools.s09.goals_policy import allocate, payment_schedule, replay

    assert str(path.dates[0].date()) == config['historical_origin']
    assert len(path.dates) == config['sessions'] + 1
    with threadpool_limits(limits=1):
        targets = allocate(path.origin_history, config)
    market = {'tradable': path.tradable, 'splits': path.splits, 'dividends': path.dividends,
              'dividend_pay_day': path.dividend_pay_day, 'sale_pay_day': path.sale_pay_day, 'trace': True}
    prices = path.prices if prices is None else prices
    results, traces, output_rows = {}, {}, []
    for profile, method, rule in product(config['profiles'], config['methods'], config['reserves']):
        payments = payment_schedule(profile, config)
        result = replay(prices, targets[method], rule, payments, config, **market)
        trace = result['trace']
        paid_on_time = reconcile(trace, payments, path, config)
        np.testing.assert_allclose(paid_on_time.sum(), result['paid_on_time'].item(), atol=2e-6, rtol=0.)
        late = (payments > paid_on_time + 1e-7)
        assert late.sum() == result['late_count'].item()
        index = (profile, method, rule)
        results[index] = result
        traces[index] = pd.DataFrame({'profile': profile, 'method': method, 'reserve': rule,
                                      'date': path.dates, 'on_time_today': paid_on_time, **trace})
        output_rows.append({
            'profile': profile, 'method': method, 'reserve': rule,
            'first_session': str(path.dates[0].date()), 'last_session': str(path.dates[-1].date()),
            'scheduled_usd': payments.sum(),
            'fixed_target_equities_fraction': targets[method].sum(),
            'scheduled_payouts': (payments > 0).sum(),
            'blocked_or_partially_filled_lines': int(trace['failed_lines'].sum()),
            'sessions_with_fills': int(np.count_nonzero(trace['turnover_today'])),
            'ending_settled_cash': trace['cash'][-1],
            'ending_receivables': trace['receivables'][-1],
            **{name: float(result[name].item()) for name in (
                'terminal_nav', 'terminal_net', 'paid', 'paid_on_time', 'arrears', 'late_count', 'max_arrears',
                'shortfall', 'fees', 'turnover', 'max_drawdown', 'wealth_loss', 'dividends',
            )},
            'unit_terminal': trace['unit_nav'][-1],
        })

    for method in config['methods']:
        for name in traces[('none', method, 'fixed')].columns.difference(['reserve']):
            assert traces[('none', method, 'fixed')][name].equals(traces[('none', method, 'adaptive')][name])
    cash_only = replay(prices, np.zeros(len(path.names)), 'fixed', payment_schedule('monthly', config),
                       config, **market)
    assert cash_only['terminal_net'].item() == config['initial_usd'] - 12 * config['monthly_usd']
    assert cash_only['unit_nav'].item() == 1 and cash_only['fees'].item() == 0 and cash_only['late_count'].item() == 0

    key = ('last', 'hybrid', 'adaptive')
    original = results[key]['trace']
    altered_prices = prices.copy()
    first_fill = int(np.flatnonzero(original['turnover_today'])[0])
    altered_prices[first_fill] *= 1 + 2 * config['price_limit']
    modified = replay(altered_prices, targets[key[1]], key[2], payment_schedule(key[0], config), config, **market)['trace']
    for name in original:
        np.testing.assert_array_equal(original[name][:first_fill], modified[name][:first_fill])
    assert modified['purchase_notional'][first_fill] == 0 < original['purchase_notional'][first_fill]
    return pd.DataFrame(output_rows), pd.concat(traces.values(), ignore_index=True), targets, {
        'common_marks': len(path.dates), 'independent_daily_reconciliations': len(traces) * len(path.dates),
        'cash_only_terminal_nav': cash_only['terminal_nav'].item(),
        'cash_only_adjusted_unit': cash_only['unit_nav'].item(),
        'future_mark_perturbation_date': str(path.dates[first_fill].date()),
        'prior_trace_survived_quote_change': True, 'non_withdrawal_reserves_coincide': True,
    }


def paired_history(summary, config):
    indexed = summary.set_index(['profile', 'method', 'reserve'])
    fields = ('terminal_net', 'paid_on_time', 'shortfall', 'fees', 'turnover', 'max_drawdown', 'unit_terminal',
              'max_arrears')
    rows = []
    for profile in config['profiles']:
        for method in config['methods']:
            rows.append((profile, 'reserve', method, 'adaptive', method, 'fixed'))
        for reserve in config['reserves']:
            for method in ('kelly', 'hybrid'):
                rows.append((profile, 'allocation', method, reserve, 'markowitz', reserve))
    return pd.DataFrame({
        'profile': profile, 'factor': factor, 'method': method, 'reserve': reserve,
        'control_method': base_method, 'control_reserve': base_reserve,
        **{name + '_delta': indexed.at[(profile, method, reserve), name] -
           indexed.at[(profile, base_method, base_reserve), name] for name in fields},
    } for profile, factor, method, reserve, base_method, base_reserve in rows)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Compare newly prepared data receipts with preserved results')
    parser.add_argument('--inputs-only', action='store_true', help='Prepare and check coverage without running policies')
    parser.add_argument('--year-2019', action='store_true', help='Replay the prespecified 2019 historical robustness slice')
    args = parser.parse_args()
    output = OUT / 'historical_2019' if args.year_2019 else OUT
    input_protocol = output / 'protocol.json' if args.year_2019 else PROTOCOL
    path, receipt = load_history(input_protocol)
    target = output / 'historical_inputs.json'
    if args.check:
        assert receipt == load_json(target)
    else:
        save_json(target, receipt)
    print(f'{len(path.dates)} historical marks, {len(path.names)} assets, {len(path.origin_history)} past closes')
    if args.inputs_only:
        return

    from tools.s09 import goals_policy

    config = load_json(POLICY_PROTOCOL)
    config = {**config, 'historical_origin': load_json(input_protocol)['nominal_window']['origin']}
    summary, daily, weights, checks = replay_history(path, config)
    pairs = paired_history(summary, config)
    outputs = []
    for name, table in [('historical_summary.csv', summary), ('historical_daily.csv', daily),
                        ('historical_pairs.csv', pairs)]:
        file = output / name
        content = table.to_csv(index=False, lineterminator='\n', float_format='%.12g')
        if args.check:
            assert content == file.read_text(encoding='utf-8'), name
        else:
            file.write_bytes(content.encode('utf-8'))
        outputs.append(file_info(file))
    result = {'policy_protocol': file_info(POLICY_PROTOCOL), 'policy_code': file_info(Path(goals_policy.__file__)),
              'historical_inputs': file_info(target), 'outputs': outputs, 'checks': checks,
              'origin_weights': {key: value.tolist() for key, value in weights.items()}}
    result_path = output / 'historical_result.json'
    if args.check:
        assert result == load_json(result_path)
    else:
        save_json(result_path, result)
    print(f'{len(summary)} historical cases, {len(pairs)} paired contrasts, {len(daily)} daily checks')


if __name__ == '__main__':
    main()
