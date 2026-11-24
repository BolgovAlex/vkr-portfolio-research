"""Evaluate the sealed M07 development fallback without reading reserved outcomes."""

import argparse
from collections import defaultdict
from decimal import Decimal, localcontext
import gzip
import json
from math import expm1, log1p
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s05_final.run import paired_bootstrap
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m07_development/summary.json'
FREEZE = ROOT / 'research/completion/m06_freeze/protocol.json'
D = Decimal
TOL = D('1e-32')
FEE = D('0.0003')
CORE_ROLES = ('development_ledger', 'technical_2020_ledger', 'ml_ledger', 'ml_summary', 'forecast_paired_metrics', 'calendar',
              'released_execution_calendar', 'development_acceptance', 'forecast_evaluation', 'forecast_protocol', 'ml_protocol')
CASH_FIELDS = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
FORECAST_NAMES = ('fixed_blend', 'ml_joint')
ML_ARMS = tuple(f'relative_{arm}' for arm in FORECAST_NAMES)


def read_frozen(path):
    seal = load_json(path)
    assert seal['id'] == 'M06-S10-freeze-r1' and seal['reserved']['admission'] is False
    assert seal['reserved']['hypothesis_status'] == 'not_evaluated' and seal['reserved']['selected_candidate'] is None
    fallback = seal['fallback']
    inputs = {}
    for role, receipt in fallback['inputs'].items():
        candidate = (ROOT / receipt['path']).resolve()
        assert candidate.is_relative_to(ROOT) and file_info(candidate)['sha256'] == receipt['sha256'], role
        inputs[role] = candidate
    assert set(CORE_ROLES) <= inputs.keys()
    rule = fallback['monthly_inference']
    assert (rule['primary_block_months'], rule['sensitivity_block_months'], rule['replicates'], rule['seed']) == (
        6, [3, 12], 10_000, 1729,
    )
    assert rule['confidence'] == .95 and rule['min_annual_relative_effect'] == .005
    assert fallback['starting_capital_usd'] == 100_000 and fallback['continuous']['development_months'] == 24
    assert fallback['execution']['commissions_bps_per_side'] == FEE * 10_000
    assert seal['reserved']['execution_fee_bps_per_side'] == 10
    assert fallback['technical_2020']['interval_inference'] is False and fallback['ml_attribution']['included_in_primary'] is False
    return fallback, inputs


def read_archive(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def calendar_schedule(path, end, *, date_column='date', signal_column='signal_at_utc'):
    data = pd.read_csv(path, usecols=[date_column, 'is_month_end', signal_column], dtype={date_column: str})
    data = data.rename(columns={date_column: 'date', signal_column: 'signal_at_utc'}).set_index('date', verify_integrity=True)
    data = data.loc[:end]
    assert data.index.is_monotonic_increasing
    following = data.index.to_series().shift(-1)
    scheduled = following.loc[data.is_month_end & data.signal_at_utc.notna() & following.notna()]
    assert not scheduled.isna().any() and scheduled.is_unique
    return data.index, scheduled.to_dict()


def check_archive_case(case, dates, execution):
    journal = case['daily_common']
    observed = [row['date'] for row in journal]
    assert observed == list(dates) and len(journal) == case['common_marks'] == case['reconciled_marks']
    assert case['stop'] is None and case['last_mark'] == dates[-1]
    nav = {row['date']: D(row['nav_usd']) for row in journal}
    assert all(value.is_finite() and value > 0 for value in nav.values())
    assert all(abs(D(row['nav_usd']) - sum(D(row[key]) for key in CASH_FIELDS)) <= TOL for row in journal)
    independent = case['accounting_full_own_trace']
    assert independent['independent_daily_nav_marks'] == len(journal)
    assert D(independent['maximum_nav_error_usd']) <= TOL
    last = nav[dates[-1]]
    assert D(case['nav_on_common_last_mark_usd']) == D(independent['terminal_nav_usd']) == last

    requests = case['orders_common']
    assert [day for day, _ in requests] == list(execution) == list(case['decisions'])
    submitted = {}
    for signal, batch in requests:
        for key, qty, limit in batch:
            order_key = (execution[signal], key)
            quantity = D(qty)
            assert order_key not in submitted and quantity and quantity == quantity.to_integral_value() and D(limit) > 0
            submitted[order_key] = quantity, D(limit)
    fees_by_day = defaultdict(D)
    notional_by_day = defaultdict(D)
    fills_seen = set()
    for day, key, qty, price, fee in case['fills_common']:
        fill_key = day, key
        quantity, limit = submitted[fill_key]
        assert fill_key not in fills_seen and D(qty) == quantity
        assert D(price) > 0
        assert (D(price) - limit) * quantity <= 0
        notional = abs(quantity) * D(price)
        assert D(fee) == notional * FEE
        fees_by_day[day] += D(fee)
        notional_by_day[day] += notional
        fills_seen.add(fill_key)
    total_fees = sum(fees_by_day.values(), D(0))
    total_notional = sum(notional_by_day.values(), D(0))
    assert len(fills_seen) == case['fills_on_common_dates'] == independent['independent_fills']
    assert D(case['fees_on_common_dates_usd']) == D(independent['fees_usd']) == total_fees
    assert D(independent['traded_notional_usd']) == total_notional
    refusals = case['execution_refusals_full_trace']
    assert len(submitted) - len(fills_seen) == sum(refusals.values())

    batches = []
    unresolved_risk = []
    for signal, day in execution.items():
        data = case['decisions'][signal]
        after = data['after_trade']
        assert after['execution_session'] == day
        posttrade = nav[day]
        assert abs(D(after['nav_usd']) - posttrade) <= TOL
        before = posttrade + fees_by_day[day]
        batches.append({'signal': signal, 'execution': day, 'pretrade_nav_usd': str(before),
                        'posttrade_nav_usd': str(posttrade), 'traded_notional_usd': str(notional_by_day[day]),
                        'fees_usd': str(fees_by_day[day]), 'normalized_turnover': str(notional_by_day[day] / before)})
        if after.get('fixed_target_passed') is not True:
            unresolved_risk.append(signal)

    peak = D(0)
    drawdown = D(0)
    for row in journal:
        current = nav[row['date']]
        peak = max(peak, current)
        from_close = 1 - current / peak
        assert abs(D(row['drawdown']) - from_close) <= TOL
        drawdown = max(drawdown, from_close)
    assert abs(D(independent['maximum_drawdown']) - drawdown) <= TOL
    return nav, {'fills': len(fills_seen), 'submitted_orders': len(submitted), 'refusals': refusals,
                 'gross_traded_notional_usd': str(total_notional), 'fees_usd': str(total_fees),
                 'maximum_daily_drawdown': str(drawdown), 'fixed_target_risk_unverified_or_failed_signals': unresolved_risk,
                 'ending_unsettled_sales_usd': str(D(journal[-1]['unsettled_sales_usd'])),
                 'ending_dividend_receivables_usd': str(D(journal[-1]['dividend_receivables_usd'])),
                 'independent_nav_maximum_error_usd': independent['maximum_nav_error_usd'], 'batches': batches}


def log_pair(nav, first, last):
    control, candidate = nav
    return (candidate[last] / candidate[first]).ln() - (control[last] / control[first]).ln()


def interval_receipt(periods, rule):
    deltas = np.array([float(period['candidate_minus_control_log']) for period in periods], dtype=float)
    mean = float(deltas.mean())
    delta = log1p(rule['min_annual_relative_effect']) / 12
    tail = (1 - rule['confidence']) / 2
    intervals = {}
    for span in (rule['primary_block_months'], *rule['sensitivity_block_months']):
        assert 1 <= span <= len(deltas)
        draws = paired_bootstrap(deltas, np.random.default_rng(rule['seed']), blocks=span, replicates=rule['replicates'])
        low, high = map(float, np.quantile(draws, [tail, 1 - tail], method='linear'))
        intervals[str(span)] = {'monthly_log_interval': [low, high], 'annual_relative_interval': [expm1(12 * low), expm1(12 * high)]}
    return {'monthly_log_effect': mean, 'annual_relative_effect': expm1(12 * mean), 'monthly_s01_practical_delta': delta,
            'effect_absolute_size_reaches_s01_threshold': abs(mean) >= delta,
            'primary_block_months': rule['primary_block_months'], 'replicates_per_block': rule['replicates'],
            'seed_per_block': rule['seed'], 'intervals_by_block_months': intervals}


def compare(cases, arms, sessions, schedule, start, end, initial_cash, *, expected_periods, years, recorded=None):
    dates = sessions[(sessions >= start) & (sessions <= end)]
    first = list(cases[arms[0]]['decisions'])
    assert first and first[0] == start and first == sorted(set(first))
    assert first == list(cases[arms[1]]['decisions'])
    execution = {signal: schedule[signal] for signal in first}
    endpoints = list(execution.values())
    assert len(endpoints) == expected_periods + 1 and all(day in dates for day in endpoints)
    bounds = [[left, right] for left, right in zip(endpoints[:-1], endpoints[1:], strict=True)]
    if recorded is not None:
        assert bounds == recorded
    paired_nav, stats = zip(*(check_archive_case(cases[arm], dates, execution) for arm in arms), strict=True)
    assert all(ledger[start] == initial_cash for ledger in paired_nav)
    assert all(D(row['batches'][0]['pretrade_nav_usd']) == initial_cash for row in stats)
    periods = [dict(start_after_execution=left, end_after_execution=right,
                    control_log=str((paired_nav[0][right] / paired_nav[0][left]).ln()),
                    candidate_log=str((paired_nav[1][right] / paired_nav[1][left]).ln()),
                    candidate_minus_control_log=str(log_pair(paired_nav, left, right))) for left, right in bounds]
    opening = log_pair(paired_nav, start, endpoints[0])
    residual = log_pair(paired_nav, endpoints[-1], end)
    complete = sum(D(period['candidate_minus_control_log']) for period in periods)
    total = log_pair(paired_nav, start, end)
    assert abs(complete + opening + residual - total) <= TOL
    for arm, ledger, row in zip(arms, paired_nav, stats, strict=True):
        batches = row['batches']
        annual_turnover = sum(D(batch['normalized_turnover']) for batch in batches) / D(years)
        row.update(initial_nav_usd=str(ledger[start]), first_execution_nav_usd=str(ledger[endpoints[0]]),
                   last_execution_nav_usd=str(ledger[endpoints[-1]]), terminal_nav_usd=str(ledger[end]),
                   full_terminal_net_return=str(ledger[end] / initial_cash - 1),
                   annualized_normalized_turnover=str(annual_turnover),
                   opening_batch_fees_usd=batches[0]['fees_usd'])
    control, candidate = paired_nav
    return {'control': arms[0], 'candidate': arms[1], 'start': start, 'last': end, 'common_closes': len(dates),
            'first_scheduled_execution': endpoints[0], 'last_scheduled_execution': endpoints[-1],
            'complete_post_execution_periods': periods,
            'initial_cash_to_first_execution_log_difference': str(opening),
            'last_execution_to_terminal_log_difference': str(residual),
            'post_execution_period_log_difference_sum': str(complete), 'full_log_wealth_difference': str(total),
            'full_terminal_relative_wealth_minus_one': str(candidate[end] / control[end] - 1),
            'candidate_minus_control_terminal_nav_usd': str(candidate[end] - control[end]),
            'candidate_minus_control_maximum_daily_drawdown': str(D(stats[1]['maximum_daily_drawdown']) - D(stats[0]['maximum_daily_drawdown'])),
            'candidate_minus_control_annualized_normalized_turnover': str(D(stats[1]['annualized_normalized_turnover']) - D(stats[0]['annualized_normalized_turnover'])),
            'annualization_years_for_full_execution_archive': years,
            'execution': dict(zip(arms, stats, strict=True))}


def ml_receipt(path, evaluation_path, ledger, expected_signals):
    forecast = pd.read_csv(path, dtype={'signal_date': str}, float_precision='round_trip')
    assert tuple(forecast.signal_date) == tuple(expected_signals)
    assert forecast.common_observed_labels.le(forecast.forecast_rows).all()
    assert forecast.set_index('signal_date').forecast_rows.to_dict() == ledger['common_name_counts']
    assert forecast.target_entry_close.le(forecast.target_exit_close).all()
    assert forecast.target_exit_close.le(ledger['common_last_session']).all()
    for _, row in forecast.iterrows():
        assert ledger['ledgers'][ML_ARMS[0]]['decisions'][row.signal_date]['after_trade']['execution_session'] == row.target_entry_close
    control, candidate = (forecast[f'{name}_centered_mse'] for name in FORECAST_NAMES)
    np.testing.assert_allclose(control - candidate, forecast.mse_improvement, rtol=0, atol=1e-17)
    result = {'dates': len(forecast), 'all_forecast_rows': int(forecast.forecast_rows.sum()),
              'common_observed_label_rows': int(forecast.common_observed_labels.sum()),
              'equal_date_centered_mse': {name: float(forecast[f'{name}_centered_mse'].mean()) for name in FORECAST_NAMES},
              'equal_date_rank_ic': {name: float(forecast[f'{name}_rank_ic'].mean()) for name in FORECAST_NAMES},
              'ml_minus_control_prediction_mse': float((candidate - control).mean()),
              'months_ml_lower_mse': int((candidate < control).sum())}
    recorded = load_json(evaluation_path)
    assert file_info(path)['sha256'] == recorded['metrics_csv_sha256']
    receipt, = [item for item in ledger['receipts'] if item['path'].endswith('/m04_forecast_pair/forecasts.csv')]
    assert receipt['sha256'] == recorded['forecast_sha256']
    assert recorded['common_observed_labels'] == result['common_observed_label_rows']
    assert recorded['equal_date_centered_mse'] == result['equal_date_centered_mse']
    assert recorded['equal_date_rank_ic'] == result['equal_date_rank_ic']
    return result


def context_receipt(cases, names, dates, execution, starting):
    result = {}
    for name in names:
        nav, measures = check_archive_case(cases[name], dates, execution)
        result[name] = {'terminal_nav_usd': str(nav[dates[-1]]),
                        'full_return': str(nav[dates[-1]] / starting - 1),
                        **{metric: measures[metric] for metric in ('fills', 'gross_traded_notional_usd', 'fees_usd',
                                                                   'maximum_daily_drawdown', 'refusals')}}
    return result


def guardrail_receipt(candidate, settings):
    observed_dd = D(candidate['candidate_minus_control_maximum_daily_drawdown'])
    observed_turnover = D(candidate['candidate_minus_control_annualized_normalized_turnover'])
    dd_limit = D(settings['guardrail_differences_drawdown_pp']) / 100
    turnover_limit = D(settings['guardrail_differences_annual_turnover_pp']) / 100
    return {'candidate_drawdown_excess_within_reference': observed_dd <= dd_limit,
            'candidate_annual_turnover_excess_within_reference': observed_turnover <= turnover_limit,
            'drawdown_excess_limit_pp': settings['guardrail_differences_drawdown_pp'],
            'annual_turnover_excess_limit_pp': settings['guardrail_differences_annual_turnover_pp']}


def run(freeze):
    freeze = freeze.resolve()
    config, inputs = read_frozen(freeze)
    continuity = config['continuous']
    year = config['technical_2020']
    trade = config['execution']
    sessions, schedule = calendar_schedule(inputs['calendar'], year['last_mark'])
    released_sessions, released_schedule = calendar_schedule(inputs['released_execution_calendar'], year['last_mark'],
                                                              date_column='session_date', signal_column='monthly_signal_at_utc')
    starts = continuity['first_signal']
    assert sessions[sessions >= starts].equals(released_sessions[released_sessions >= starts])
    assert {day: following for day, following in schedule.items() if day >= starts} == {
        day: following for day, following in released_schedule.items() if day >= starts}
    initial_cash = D(config['starting_capital_usd'])
    broad = read_archive(inputs['development_ledger'])
    technical = read_archive(inputs['technical_2020_ledger'])
    ml = read_archive(inputs['ml_ledger'])
    ml_setup = config['ml_attribution']
    ml_policy = load_json(inputs['ml_protocol'])
    forecast_policy = load_json(inputs['forecast_protocol'])
    assert tuple(ml['predeclared_control_then_candidate']) == ML_ARMS == (ml_setup['control'], ml_setup['diagnostic'])
    assert forecast_policy['fit_at_utc'] == ml_setup['prediction_fit_at_utc']
    assert forecast_policy['horizon_sessions'] == trade['scenario_block_sessions'] and forecast_policy['forecast_first_signal'] == year['first_mark']
    assert forecast_policy['last_development_session'] == year['last_mark']
    assert ml_policy['pvh_date'] == ml['pvh_date'] == ml_setup['pvh_date']
    assert load_json(inputs['ml_summary']) == {key: value for key, value in ml.items() if key != 'ledgers'}
    assert ml['primary_ml_admitted'] is False and ml['risk_assessment_common_historical_law'] and ml['all_requested_sessions']
    assert broad['fixed_position_path_risk_only'] and broad['completed_common_months'] == continuity['development_months']
    arms = config['arms']['control'], config['arms']['diagnostic']
    assert arms == ('markowitz', 'kelly')
    context_arms = config['arms']['context']
    start, end = broad['first_common_mark'], broad['last_common_mark']
    assert (start, end) == (starts, continuity['last_close'])
    with localcontext() as context:
        context.prec = 60
        main = compare(broad['methods'], arms, sessions, schedule, start, end, initial_cash,
                       expected_periods=continuity['development_months'], years=2, recorded=broad['completed_months_schedule'])
        assert main['common_closes'] == broad['common_marks'] == continuity['common_daily_marks']
        assert main['first_scheduled_execution'] == continuity['first_close']
        main['monthly_inference'] = interval_receipt(main['complete_post_execution_periods'], config['monthly_inference'])
        main['s01_observed_guardrail_references'] = guardrail_receipt(main, trade)
        main['retrospective_context'] = context_receipt(broad['methods'], context_arms,
                                                        sessions[(sessions >= start) & (sessions <= end)],
                                                        {day: schedule[day] for day in broad['methods'][arms[0]]['decisions']}, initial_cash)
        accepted = load_json(inputs['development_acceptance'])
        assert accepted['status'] == 'accepted_for_development' and accepted['completed_common_months'] == continuity['development_months']
        for arm in arms:
            assert D(accepted['long_methods'][arm]['terminal_nav_usd']) == D(main['execution'][arm]['terminal_nav_usd'])
        assert list(technical['pvh_cases']) == year['pvh_dates']
        branches = {}
        for pvh, market in technical['pvh_cases'].items():
            assert market['complete'] and market['common_marks'] == year['common_daily_marks']
            assert (market['first_session'], market['last_common_session']) == (year['first_mark'], year['last_mark'])
            branch = compare(market['methods'], arms, sessions, schedule, market['first_session'], market['last_common_session'],
                             initial_cash, expected_periods=year['completed_months'], years=1)
            assert branch['first_scheduled_execution'] == year['first_execution']
            branch['s01_observed_guardrail_references'] = guardrail_receipt(branch, trade)
            branch['retrospective_context'] = context_receipt(market['methods'], context_arms,
                                                              sessions[(sessions >= year['first_mark']) & (sessions <= year['last_mark'])],
                                                              {day: schedule[day] for day in market['methods'][arms[0]]['decisions']}, initial_cash)
            branches[pvh] = branch
        ml_pair = compare(ml['ledgers'], ML_ARMS, sessions, schedule, ml['common_first_session'], ml['common_last_session'],
                          initial_cash, expected_periods=year['completed_months'], years=1)
        assert ml_pair['common_closes'] == ml['common_marks'] == year['common_daily_marks']
        assert ml_pair['first_scheduled_execution'] == year['first_execution']
        assert D(ml_pair['candidate_minus_control_terminal_nav_usd']) == D(ml['candidate_minus_control_terminal_nav_usd'])
        assert abs(float(ml_pair['full_log_wealth_difference']) - ml['pair_net_log_wealth_difference']) < 1e-14
        forecast = ml_receipt(inputs['forecast_paired_metrics'], inputs['forecast_evaluation'], ml,
                              ml['ledgers'][ML_ARMS[0]]['decisions'])
    return {'freeze_id': 'M06-S10-freeze-r1', 'freeze': file_info(freeze), 'reserved_final_hypothesis_status': 'not_evaluated',
            'study_classification': 'conditional_development_diagnostic', 'net_commission_bps_per_trade_side': 3,
            'reserved_outcome_files_read': False, 'candidate_selected': False,
            's01_final_comparison_commission_bps_per_trade_side': 10, 'adaptive_policy_annual_var_certified': False,
            'estimand': 'Monthly log wealth difference, post-execution close to next post-execution close. The initial cash-to-execution and terminal residual stay outside the monthly bootstrap and are included in the full terminal comparison.',
            'turnover_method': trade['turnover'], 'common_execution_calendars_verified': ['long_history', 'released_v1'],
            'development_kelly_vs_markowitz': main, 'separate_technical_2020_by_pvh_date': branches,
            'separate_ml_attribution': {'forecast_point_metrics': forecast, 'net_kelly_pair': ml_pair,
                                        'pvh_date': ml['pvh_date'], 'primary_ml_admitted': False},
            'evaluator_code': file_info(Path(__file__)),
            'inputs': {role: file_info(path) for role, path in inputs.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--freeze', type=Path, default=FREEZE)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run(args.freeze)
    if args.check:
        assert load_json(args.output) == result
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        save_json(args.output, result)
    print(result['study_classification'], result['reserved_final_hypothesis_status'])


if __name__ == '__main__':
    main()
