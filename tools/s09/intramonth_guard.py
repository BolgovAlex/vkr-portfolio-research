"""Replay calendar and between-rebalance drawdown rules on the S04 nominal ledger."""

from argparse import ArgumentParser
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal as D, localcontext
from hashlib import sha256
from pathlib import Path
import platform
from unittest.mock import patch

import numpy as np
import pandas as pd
import pyarrow
import scipy
from threadpoolctl import threadpool_limits

from tools import s06_paths, s06_scenarios
from tools.data_foundation import s04_r4_cash_series as terms
from tools.s07 import allocation
from tools.s09 import conditional_path_2020 as baseline
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s09/intramonth_guard'
PROTOCOL = OUT / 'protocol.json'
ENGINE = baseline.ENGINE
VERIFIER = baseline.VERIFIER
ZERO = D(0)
ONE = D(1)


@dataclass
class Guard:
    monitoring: str
    rule: dict
    peak: D
    mode: str = 'normal'
    hard_since: int | None = None

    def decide(self, index, nav, held, closes, month_target, weekly_check):
        """Use only today's post-close account state to determine a future order batch."""
        self.peak = max(self.peak, nav)
        drawdown = ONE - nav / self.peak
        equity = sum((qty * closes[key] for key, qty in held.items()), ZERO) / nav
        observed = self.monitoring == 'daily' or (self.monitoring == 'weekly' and weekly_check)
        previous = self.mode
        reason = 'hold'
        targets = None
        if self.mode == 'hard':
            enough_sessions = index - self.hard_since >= self.rule['hard_minimum_sessions']
            if month_target is not None and enough_sessions and not held:
                self.mode, self.hard_since, self.peak = 'normal', None, nav
                reason = 'hard_release_monthly'
            else:
                targets = {} if held else None
                reason = 'hard_retry' if held else 'hard_wait'
        elif observed:
            if drawdown >= D(self.rule['hard_drawdown']):
                self.mode, self.hard_since = 'hard', index
                targets = {} if held else None
                reason = 'hard_enter'
            elif drawdown >= D(self.rule['soft_drawdown']) and self.mode == 'normal':
                self.mode, reason = 'soft', 'soft_enter'
            elif drawdown <= D(self.rule['soft_release_drawdown']) and self.mode == 'soft':
                self.mode, reason = 'normal', 'soft_release'

        if self.mode != 'hard' and month_target is not None:
            targets = month_target
            if self.mode == 'soft':
                total = sum(month_target.values(), ZERO)
                cap = D(self.rule['soft_equity_ceiling'])
                if total > cap:
                    targets = {key: weight * cap / total for key, weight in month_target.items()}
            if reason == 'hold':
                reason = 'monthly'
        elif self.mode == 'soft' and observed and equity > D(self.rule['soft_equity_ceiling']):
            cap = D(self.rule['soft_equity_ceiling'])
            targets = {key: qty * closes[key] / nav * cap / equity for key, qty in held.items()}
            if reason == 'hold':
                reason = 'soft_trim'

        return targets, {'decision': reason, 'mode_before': previous, 'mode_after': self.mode,
                         'risk_checked': observed, 'monthly_signal': month_target is not None,
                         'risk_peak_usd': self.peak, 'risk_drawdown_before_reset': drawdown,
                         'equity_fraction_before_order': equity,
                         'equity_target': None if targets is None else sum(targets.values(), ZERO)}


def check_guard(rule):
    """Check state transitions using hand-computable closes and holdings."""
    model = Guard('daily', rule, D(100))
    held, closes = {'A': D(8)}, {'A': D(10)}
    trimmed, soft = model.decide(1, D(92), held, closes, None, False)
    assert trimmed == {'A': D('0.40')} and soft['decision'] == 'soft_enter'
    zero, hard = model.decide(2, D(89), held, closes, None, False)
    assert zero == {} and hard['decision'] == 'hard_enter'
    zero, retry = model.decide(3, D(89), held, closes, None, False)
    assert zero == {} and retry['decision'] == 'hard_retry'
    cash, early = model.decide(11, D(89), {}, {}, {'A': D('.5')}, False)
    assert cash is None and early['decision'] == 'hard_wait'
    cash, residual = model.decide(12, D(89), held, closes, {'A': D('.5')}, False)
    assert cash == {} and residual['decision'] == 'hard_retry'
    resumed, release = model.decide(13, D(89), {}, {}, {'A': D('.5')}, False)
    assert resumed == {'A': D('.5')} and release['decision'] == 'hard_release_monthly'
    assert release['risk_peak_usd'] == D(89) and release['risk_drawdown_before_reset'] == D('.11')
    weekly = Guard('weekly', rule, D(100))
    none, unobserved = weekly.decide(1, D(89), held, closes, None, False)
    assert none is None and unobserved['mode_after'] == 'normal'
    _, observed = weekly.decide(2, D(89), held, closes, None, True)
    assert observed['decision'] == 'hard_enter'
    band, fee = D('.05'), D('.0003')
    sale, = baseline.nominal_orders({}, closes, held, D(89), D(9), fee, band)
    assert sale == ('A', D(-8), D('9.50')) and D('9.49') < sale[2]
    retry, = baseline.nominal_orders({}, {'A': D('9.49')}, held, D('84.92'), D(9), fee, band)
    assert retry == ('A', D(-8), D('9.02'))
    return ['soft_sell_only', 'hard_exit_then_retry', 'hard_wait_minimum_and_zero_residual',
            'hard_release_resets_risk_peak', 'weekly_check_and_hard_retry_are_separate']


def nominal_inputs():
    prior = terms.exits
    inputs = prior.load_r4_inputs()
    references = {(date.fromisoformat(row['date']), prior.aph.SECURITY): row
                  for row in load_json(prior.exit_check.OUT)['sale_references']}
    cash_files = [(terms.early.TERMS, 5), (terms.TERMS, 9), (terms.ALTRIA, 1), (terms.AGILENT, 1)]
    for path, count in cash_files:
        assert terms.r3.apply_cash(inputs[1], path) == {'added': count}
    witnesses = [prior.BASELINE, prior.exit_check.OUT, terms.BASELINE, *(path for path, _ in cash_files)]
    return prior.with_liquidations(inputs, references), witnesses


def window_inputs(all_inputs, calendar, window):
    marks, actions, original, clocks, releases, tape, halts, trade_keys, universe, files = all_inputs
    start, end = (date.fromisoformat(window[key]) for key in ('first_session', 'last_session'))
    common_clocks = {day: close for day, close in clocks.items() if start <= day <= end}
    days = list(common_clocks)
    assert days == list(calendar.loc[str(start):str(end)].index.date) and [days[0], days[-1]] == [start, end]
    monthly = {day: original[day] for day in days[:-1] if day in original}
    assert monthly.keys() == set(calendar.loc[pd.to_datetime(days[:-1])].query('is_month_end').index.date)

    daily_signals = {}
    for day, next_day in zip(days, days[1:]):
        bar_available = calendar.at[pd.Timestamp(day), 'daily_bar_available_at_utc']
        assert common_clocks[day] < bar_available < common_clocks[next_day]
        if day in monthly:
            frame = monthly[day]
            assert frame.next_scheduled_session.eq(pd.Timestamp(next_day)).all()
            assert bar_available <= frame.signal_at_utc.min() and frame.signal_at_utc.max() < common_clocks[next_day]
        else:
            frame = pd.DataFrame({'signal_date': [pd.Timestamp(day)], 'signal_at_utc': [bar_available],
                                  'next_scheduled_session': [pd.Timestamp(next_day)]})
        daily_signals[day] = frame

    weekly_checks = set(calendar.groupby(calendar.index.to_period('W-FRI')).tail(1).index.date) & set(days[:-1])
    window_marks = marks.loc[pd.IndexSlice[pd.Timestamp(start):pd.Timestamp(end), :], :].copy()
    window_marks.index = window_marks.index.remove_unused_levels()
    inputs = (window_marks, actions, daily_signals, common_clocks, releases, tape, halts, trade_keys, universe, files)
    return inputs, monthly, weekly_checks


def fit_monthly(protocol, allocation_rule, scenario_rule, calendar, roster, prices, monthly):
    weights, fit_rows, prefix_checks = {}, [], 0
    horizon = allocation_rule['block_sessions']
    fee = allocation_rule['fee_bps_per_trade_side'] / 10000
    for index, (day, signal) in enumerate(monthly.items()):
        members = roster.loc[roster.signal_date.eq(str(day)), ['security_id', 'provider_ticker']]
        size = scenario_rule['historical_sessions']
        assert calendar.loc[:str(day), 'daily_bar_available_at_utc'].tail(size).le(signal.signal_at_utc.min()).all()
        names, history = baseline.past_roster(signal, members, prices, day, size, 'low_volatility', protocol['name_count'])
        if index == 0:
            alternate = prices.copy()
            alternate.loc[alternate.index > str(day), :] = -1
            alt_names, alt_history = baseline.past_roster(signal, members, alternate, day, size,
                                                         'low_volatility', protocol['name_count'])
            assert names == alt_names
            np.testing.assert_array_equal(history, alt_history)
            prefix_checks += 1
        (law, _), _ = s06_scenarios.joint_blocks(history, horizon, scenario_rule['recency_half_life_sessions'],
                                               scenario_rule['common_mean_shrinkage'])
        paths, draws = s06_paths.path_factors(history, law, horizon, allocation_rule['sessions_per_year'] // horizon,
                                            allocation_rule['selection_paths'], protocol['seed'] + index)
        probability = np.full(len(paths), 1 / len(paths))
        for method in protocol['methods']:
            fit = allocation.solve_allocation(
                method, paths[:, -1] - 1, probability, max_weight=allocation_rule['max_name_fraction'],
                max_risky_weight=allocation_rule['max_equity_fraction'], fee_rate=fee,
                gamma=allocation_rule['markowitz_gamma'],
            )
            assert fit.success, (day, method, fit.status, fit.message)
            by_name = {key: D(str(weight)) for key, weight in zip(names, fit.weights, strict=True)}
            weights[day, method] = by_name
            draw_id = sha256(draws.tobytes()).hexdigest()
            fit_rows.extend({'date': day, 'method': method, 'security_id': key, 'target_weight': value,
                             'seed': protocol['seed'] + index, 'draws_sha256': draw_id} for key, value in by_name.items())
    return weights, fit_rows, prefix_checks


def replay(protocol, window, case, inputs, monthly, weekly_checks, weights, mutation=None):
    method, monitoring = case
    plan = {**protocol, **window, 'last_signal': str(list(inputs[2])[-1])}
    initial, band = D(plan['initial_capital_usd']), D(plan['limit_band'])
    main_guard = Guard(monitoring, protocol['risk'], initial)
    check_guard = Guard(monitoring, protocol['risk'], initial)
    days = {day: index for index, day in enumerate(inputs[3])}
    references = {day: {key: D(str(value)) for key, value in
                        frame.set_index('security_id').close_nominal_candidate_usd.items()}
                  for day, frame in monthly.items()}
    diagnostics = {}

    def decide(guard, day, nav, units, closing):
        targets, diagnostic = guard.decide(days[day], nav, units, closing, weights.get((day, method)), day in weekly_checks)
        return targets, diagnostic, {**closing, **references.get(day, {})}

    def orders(snapshot, signal, nav, cash, policy, _, fee, *, round_limits):
        assert round_limits and policy == '_'.join(case)
        day = signal.signal_date.iloc[0].date()
        units = {key: quantity for key, quantity in snapshot.positions.items() if quantity}
        closing = {key: snapshot.marks[key].value for key in units}
        targets, diagnostic, reference = decide(main_guard, day, nav, units, closing)
        batch = baseline.nominal_orders(targets, reference, units, nav, cash, fee, band)
        if diagnostic['mode_after'] == 'hard' or (day not in monthly and targets):
            assert all(quantity < 0 for _, quantity, _ in batch)
        diagnostics[day] = diagnostic
        return batch

    def independent(_, __, signal, units, closing, nav, cash, funds, fee):
        day = signal.signal_date.iloc[0].date()
        targets, diagnostic, reference = decide(check_guard, day, nav, units, closing)
        for key, observed in diagnostic.items():
            expected = diagnostics[day][key]
            if isinstance(observed, D) and isinstance(expected, D):
                assert abs(observed - expected) < D('1e-22'), (day, case, key, observed, expected)
            else:
                assert observed == expected, (day, case, key, observed, expected)
        return baseline.independent_orders(targets, reference, units, nav, cash, fee, band)

    with patch.object(ENGINE, 'order_batch', orders):
        trace = ENGINE.replay(plan, inputs, start=date.fromisoformat(window['first_session']), policy='_'.join(case),
                              bps=plan['commission_bps_per_side'], mutation=mutation)
    with patch.object(VERIFIER, 'recalculate_orders', independent):
        checks, daily = VERIFIER.reconcile(case, plan, inputs, trace, {}, mutation=mutation)
    return trace, checks, daily, diagnostics


def collect_orders(trace, inputs, diagnostics):
    fills = {(day, key): (qty, price, fee) for day, key, qty, price, fee in trace[2]}
    assert len(fills) == len(trace[2])
    marks, actions, signals, _, _, _, halts, trade_keys, _, _ = inputs
    stop = trace[0]['unknown']
    for day, _, batch in trace[1]:
        signal = signals[day]
        close_day = signal.next_scheduled_session.iloc[0].date()
        for key, qty, limit in batch:
            match = fills.get((close_day, key))
            mark = (pd.Timestamp(close_day), key)
            quote = marks.at[mark, baseline.joint.MARK] if mark in marks.index else np.nan
            event = actions.get(close_day, {}).get(key)
            if match:
                actual, price, fee = match
                assert actual == qty and fee == abs(qty * price) * D('.0003') and day < close_day
                status = 'filled'
            elif stop and str(close_day) >= stop['day']:
                status = 'account_stopped_before_fill'
            elif (close_day, key) in halts:
                status = 'source_halt_at_close'
            elif (close_day, key) not in trade_keys:
                status = 'no_independent_positive_volume_on_session'
            elif pd.isna(quote) or (event and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                status = 'unknown_price_or_event'
            elif (qty > 0 and D(str(quote)) > limit) or (qty < 0 and D(str(quote)) < limit):
                status = 'outside_presubmitted_limit'
            else:
                assert qty > 0
                status = 'insufficient_settled_cash'
            yield {'signal_date': day, 'confirmation_at_utc': signal.signal_at_utc.max(),
                   'attempt_date': close_day, 'security_id': key, 'quantity': qty, 'limit_usd': limit,
                   'observed_close_usd': None if pd.isna(quote) else D(str(quote)), 'status': status,
                   'fill_usd': None if match is None else match[1], 'fee_usd': None if match is None else match[2],
                   'decision': diagnostics[day]['decision'], 'risk_mode': diagnostics[day]['mode_after']}


def check_execution(protocol, window, cases, inputs, monthly, weekly_checks, weights):
    """Change an execution quote without changing order information on previous closes."""
    key_case = ('kelly', 'calendar')
    original = cases[key_case][0]
    first_buy = next(row for row in original[2] if row[2] > 0)
    altered = replay(protocol, window, key_case, inputs, monthly, weekly_checks, weights, mutation=first_buy[:2])[0]
    assert [row for row in original[1] if row[0] < first_buy[0]] == [row for row in altered[1] if row[0] < first_buy[0]]
    assert [row for row in original[3] if row[0] < first_buy[0]] == [row for row in altered[3] if row[0] < first_buy[0]]
    assert not any(row[:2] == first_buy[:2] for row in altered[2])
    checks = {'first_buy_test': {'date': str(first_buy[0]), 'security_id': first_buy[1],
                                'prior_orders_and_nav_unchanged': True, 'fill_refused': True}}

    for case, (original, _, _, diagnostics) in cases.items():
        if case[1] == 'calendar':
            continue
        orders = list(collect_orders(original, inputs, diagnostics))
        risk_sale = next((row for row in orders if row['status'] == 'filled' and row['quantity'] < 0 and
                          not diagnostics[row['signal_date']]['monthly_signal']), None)
        if risk_sale is None:
            continue
        close_day, security = risk_sale['attempt_date'], risk_sale['security_id']
        marks = inputs[0].copy()
        changed = marks.at[(pd.Timestamp(close_day), security), baseline.joint.MARK] * .8
        assert D(str(changed)) < risk_sale['limit_usd']
        marks.at[(pd.Timestamp(close_day), security), baseline.joint.MARK] = changed
        altered = replay(protocol, window, case, (marks, *inputs[1:]), monthly, weekly_checks, weights)[0]
        assert [row for row in original[1] if row[0] < close_day] == [row for row in altered[1] if row[0] < close_day]
        assert [row for row in original[3] if row[0] < close_day] == [row for row in altered[3] if row[0] < close_day]
        assert not any(row[:2] == (close_day, security) for row in altered[2])
        checks['risk_sale_test'] = {'date': str(close_day), 'security_id': security, 'policy': '_'.join(case),
                                   'prior_orders_and_nav_unchanged': True, 'fill_refused': True}
        break
    return checks


def summarize(daily, orders, diagnostics, common_end, planned_end, initial):
    common = [row for row in daily if row['date'] <= common_end]
    dates = {row['date'] for row in common}
    nav = np.array([float(row['nav_usd']) for row in common])
    trough = max(common, key=lambda row: row['drawdown'])
    peak = max((row for row in common if row['date'] <= trough['date']), key=lambda row: row['nav_usd'])
    fills = [row for row in orders if row['attempt_date'] in dates and row['status'] == 'filled']
    fees = sum((row['fee_usd'] for row in fills), ZERO)
    turnover = sum((abs(row['quantity']) * row['fill_usd'] for row in fills), ZERO) / initial
    modes = Counter(row['mode_after'] for day, row in diagnostics.items() if day <= common_end)
    events = Counter(row['decision'] for day, row in diagnostics.items() if day <= common_end)
    intramonth_fills = [row for row in fills if not diagnostics[row['signal_date']]['monthly_signal']]
    return {'common_end': common_end, 'common_sessions': len(common), 'full_common_window': common_end == planned_end,
            'case_last_session': daily[-1]['date'], 'case_complete': daily[-1]['date'] == planned_end,
            'terminal_nav_usd': float(common[-1]['nav_usd']), 'net_return': float(common[-1]['nav_usd'] / initial - ONE),
            'log_return': float(np.log(nav[-1] / float(initial))), 'max_drawdown': float(trough['drawdown']),
            'drawdown_peak': peak['date'], 'drawdown_trough': trough['date'],
            'annualized_realized_volatility': float(np.std(nav[1:] / nav[:-1] - 1, ddof=1) * np.sqrt(252)),
            'sessions_at_or_above_15pct_drawdown': sum(row['drawdown'] >= D('.15') for row in common),
            'traded_notional_over_initial': float(turnover), 'fees_usd': float(fees), 'fills': len(fills),
            'risk_only_fills': len(intramonth_fills), 'soft_entries': events['soft_enter'],
            'hard_entries': events['hard_enter'], 'hard_retry_signals': events['hard_retry'],
            'hard_releases': events['hard_release_monthly'], 'soft_signal_days': modes['soft'], 'hard_signal_days': modes['hard'],
            'refused_attempts': sum(row['attempt_date'] in dates and row['status'] != 'filled' for row in orders)}


def compare(summaries):
    pairs = [(method, frequency, method, control) for method in ('kelly', 'markowitz')
             for frequency, control in (('daily', 'calendar'), ('weekly', 'calendar'), ('daily', 'weekly'))]
    pairs += [('kelly', frequency, 'markowitz', 'calendar') for frequency in ('calendar', 'weekly', 'daily')]
    fields = ('net_return', 'log_return', 'max_drawdown', 'annualized_realized_volatility',
              'sessions_at_or_above_15pct_drawdown', 'traded_notional_over_initial', 'fees_usd')
    return [{'method': first, 'monitoring': left, 'comparison_method': second, 'comparison_monitoring': right,
             **{f'diff_{field}': summaries[first, left][field] - summaries[second, right][field] for field in fields}}
            for first, left, second, right in pairs]


def run(protocol, check, started):
    scenario_rule = load_json(ROOT / protocol['scenario_protocol'])
    allocation_rule = load_json(ROOT / protocol['allocation_protocol'])
    assert allocation_rule['fee_bps_per_trade_side'] == int(protocol['commission_bps_per_side'])
    assert len(protocol['methods']) * len(protocol['monitoring']) == protocol['max_cases_per_window']
    last_price = max(window['last_session'] for window in protocol['windows'])
    assert last_price <= protocol['development_end']
    calendar, roster, prices, price_receipts = s06_scenarios.load_frozen_inputs({**scenario_rule, 'development_end': last_price})
    assert prices.index.max() == pd.Timestamp(last_price)
    inputs, witnesses = nominal_inputs()
    print('Loaded S04 conditional nominal marks and common S06 history', flush=True)

    data = {file: [] for file in ('summary', 'pairs', 'daily', 'decisions', 'orders', 'monthly_weights')}
    results, checks_by_window = {}, {}
    with localcontext() as context, threadpool_limits(limits=1):
        context.prec = 40
        unit_checks = check_guard(protocol['risk'])
        for window in protocol['windows']:
            name = window['name']
            on_window, monthly, weekly_checks = window_inputs(inputs, calendar, window)
            fitted, weight_rows, prefix_checks = fit_monthly(protocol, allocation_rule, scenario_rule, calendar, roster,
                                                            prices, monthly)
            data['monthly_weights'].extend({'window': name, **row} for row in weight_rows)
            cases = {(method, frequency): replay(protocol, window, (method, frequency), on_window, monthly,
                                                 weekly_checks, fitted)
                     for method in protocol['methods'] for frequency in protocol['monitoring']}
            verification = check_execution(protocol, window, cases, on_window, monthly, weekly_checks, fitted)
            verification['historical_price_prefix_checks'] = prefix_checks
            checks_by_window[name] = verification
            planned_end = date.fromisoformat(window['last_session'])
            common_end = min(daily[-1]['date'] for _, _, daily, _ in cases.values())
            common_dates = [day for day in on_window[3] if day <= common_end]
            summaries = {}
            results[name] = {'common_end': str(common_end), 'planned_end': str(planned_end),
                             'planned_sessions': len(on_window[3]), 'common_sessions': len(common_dates), 'cases': {}}
            for case, (trace, audit, daily, diagnostics) in cases.items():
                assert [row['date'] for row in daily if row['date'] <= common_end] == common_dates
                orders = list(collect_orders(trace, on_window, diagnostics))
                refused = Counter(row['status'] for row in orders if row['status'] not in
                                  ('filled', 'account_stopped_before_fill'))
                assert dict(refused) == trace[0]['refusals']
                assert sum(row['status'] == 'filled' for row in orders) == len(trace[2])
                summary = summarize(daily, orders, diagnostics, common_end, planned_end, D(protocol['initial_capital_usd']))
                summaries[case] = summary
                keys = {'window': name, 'method': case[0], 'monitoring': case[1]}
                data['summary'].append({**keys, **summary})
                data['daily'].extend({**keys, **row, 'common_prefix': row['date'] <= common_end} for row in daily)
                data['decisions'].extend({**keys, 'date': day, **row} for day, row in diagnostics.items())
                data['orders'].extend({**keys, **row} for row in orders)
                results[name]['cases']['_'.join(case)] = {'engine': trace[0], 'reconciliation': audit}
            data['pairs'].extend({'window': name, **row} for row in compare(summaries))
            print(name, 'common through', common_end, 'of', planned_end, flush=True)

    output = []
    for key, values in data.items():
        path = OUT / f'{key}.csv'
        serialized = pd.DataFrame(values).to_csv(index=False, lineterminator='\n')
        if check:
            assert path.read_text(encoding='utf-8') == serialized, key
        else:
            path.write_text(serialized, encoding='utf-8', newline='\n')
        output.append(file_info(path))
    input_receipts, code = baseline.joint.stage_receipts(inputs[-1])
    input_paths = [PROTOCOL, ROOT / protocol['scenario_protocol'], ROOT / protocol['allocation_protocol'],
                   s06_scenarios.S02 / 'build_manifest.json', s06_scenarios.S02 / 'protocol.json', *witnesses]
    code_paths = [Path(module.__file__) for module in (baseline, terms, terms.exits, s06_paths, s06_scenarios, allocation)]
    receipt = {'run_id': protocol['id'], 'status': 'complete_with_shared_prefixes', 'stage': protocol['stage'],
               'question_id': protocol['question_id'], 'reason_for_run': protocol['reason_for_run'],
               'protocol_id': protocol['id'], 'configuration': protocol, 'seed': protocol['seed'],
               'data_period': [min(window['first_session'] for window in protocol['windows']), last_price],
               'latest_candidate_training_price': str(prices.index.max().date()), 'fit_label_cutoff': None,
               'inputs': list({row['path']: row for row in [*input_receipts, *price_receipts,
                                                            *(file_info(path) for path in input_paths)]}.values()),
               'code': list({row['path']: row for row in [*code, *(file_info(path) for path in [Path(__file__), *code_paths])]}.values()),
               'environment': {'python': platform.python_version(), 'numpy': np.__version__, 'scipy': scipy.__version__,
                               'pandas': pd.__version__, 'pyarrow': pyarrow.__version__},
               'outputs': output, 'metrics': {'windows': len(results), 'runs': len(data['summary']),
                                             'complete_windows': sum(row['common_end'] == row['planned_end'] for row in results.values()),
                                             'independently_reconciled_daily_marks': len(data['daily'])},
               'runs': results, 'verification': {'risk_state_tests': unit_checks, 'windows': checks_by_window},
               'strict_exchange_fills_certified': False, 'reserved_outcomes_read': False, 'errors': []}
    if check:
        assert receipt == {key: value for key, value in load_json(OUT / 'result.json').items()
                           if key not in ('started_at', 'ended_at')}
        print('Reproduced all CSVs, receipts, and results', flush=True)
    else:
        save_json(OUT / 'result.json', {**receipt, 'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat()})


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Compare against saved CSVs and input hashes')
    args = parser.parse_args()
    run(load_json(PROTOCOL), args.check, datetime.now(timezone.utc).isoformat())


if __name__ == '__main__':
    main()
