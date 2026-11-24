"""Verify the first common broad S02/S04 decision and conditional execution."""

from argparse import ArgumentParser
from datetime import date
from decimal import localcontext
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import conditional_path_2020 as replay
from tools.s09 import released_2020_crosscheck as released
from tools.stage_close.s03 import ROOT, file_info, load_json


ORIGIN = date(2019, 12, 31)
EXECUTION = date(2020, 1, 2)
METHODS = ('cash', 'equal', 'kelly', 'markowitz')
OUT = ROOT / 'research/completion/wide_2020_first_trade.json'


def fit_inputs(signal, admissions, bars, sessions, history_size):
    day = pd.Timestamp(ORIGIN)
    names, prices = released.month_inputs(signal, day, history_size, admissions, bars, sessions)
    candidates = signal[['security_id', 'close_nominal_candidate_usd']].merge(
        names, on='security_id', validate='one_to_one',
    )
    complete = prices.notna().all(axis=0)
    selected = candidates.loc[
        candidates.provider_ticker.map(complete) & candidates.close_nominal_candidate_usd.gt(0)
    ].sort_values('security_id')
    history = np.ascontiguousarray(prices[selected.provider_ticker].to_numpy())
    return tuple(selected.security_id), history, len(names), len(candidates)


def describe_kelly_design(history, law, weights, path, profile, seed):
    block = path['block_sessions']
    year = path['sessions_per_year']
    paths, _ = replay.s06_paths.path_factors(history, law, block, year // block, path['selection_paths'], seed)
    coefficients = replay.path_allocation.gradients(paths, path['fee_bps_per_trade_side'] / 10000)
    covariance = np.cov(law, rowvar=False, ddof=0) * (year / block)
    residuals = replay.path_allocation.risk_rows(
        coefficients, profile, [0, year + 1], covariance, weights, cuts=False,
    )
    names = (
        'annual_terminal_loss_tail_average_minus_limit',
        'path_drawdown_tail_average_minus_limit',
        'annual_volatility_minus_limit',
    )
    return residuals, dict(zip(names, residuals.round(10).tolist(), strict=True))


def ledger_hash(value):
    return sha256(json.dumps(value, separators=(',', ':'), default=str).encode()).hexdigest()


def run():
    plan = load_json(replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    path = load_json(ROOT / plan['path_protocol'])
    profile = path['profiles'][plan['common_profile']]
    stock, _, _ = replay.joint.study_inputs(settings)
    marks, actions, signals, clocks, releases, tape, halts, trade_keys, universe, files = stock
    signal = signals[ORIGIN]

    day = pd.Timestamp(ORIGIN)
    fields = [('signal_date', '=', day)]
    admissions = pd.read_parquet(released.ADMISSIONS, filters=fields).merge(
        pd.read_parquet(released.WINDOWS, filters=fields),
        on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one',
    )
    sessions = pd.read_csv(replay.s06_scenarios.CALENDAR, usecols=['date', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date')
    sessions['daily_bar_available_at_utc'] = pd.to_datetime(
        sessions.daily_bar_available_at_utc, utc=True, format='mixed',
    )
    history_first = sessions.loc[:day].tail(rule['historical_sessions']).index[0]
    bars = pd.read_parquet(released.BARS, filters=[
        ('session_date', '>=', history_first), ('session_date', '<=', pd.Timestamp(EXECUTION)),
    ])
    manifest = load_json(released.MANIFEST)
    assert [file_info(released.BARS), file_info(released.WINDOWS)] == manifest['outputs']
    assert file_info(released.ADMISSIONS) in manifest['inputs']
    inputs = (signal, admissions, bars, sessions, rule['historical_sessions'])
    names, history, s02_count, shared_count = fit_inputs(*inputs)
    assert len(names) == shared_count > plan['name_count']
    altered_bars = bars.copy()
    altered_bars.loc[altered_bars.session_date.gt(day), 'adjusted_close_archive'] = -1
    altered_names, altered_history, *_ = fit_inputs(
        signal, admissions, altered_bars, sessions, rule['historical_sessions'],
    )
    assert bars.session_date.gt(day).any() and altered_names == names
    np.testing.assert_array_equal(altered_history, history)

    with threadpool_limits(limits=1):
        law = replay.blocks(history, rule, recent=False)
        fits = replay.model_weights(history, (law, law), path, profile, METHODS,
                                    plan['seed'], plan['evaluation_seed'])
        residuals, kelly_design = describe_kelly_design(history, law, fits['kelly']['weights'], path, profile,
                                                        plan['seed'])
    np.testing.assert_allclose(residuals.max(), fits['kelly']['design_max_risk_residual'], atol=1e-12, rtol=0)
    assert len({fit['sample_digest'] for fit in fits.values()}) == 1

    first_trade_settings = {**settings, 'first_session': str(ORIGIN), 'last_session': str(EXECUTION),
                            'last_signal': str(ORIGIN)}
    first_trade_inputs = (
        marks.loc[pd.IndexSlice[day:pd.Timestamp(EXECUTION), :], :],
        replay.joint.select_days(actions, ORIGIN, EXECUTION),
        {ORIGIN: signal.loc[signal.security_id.isin(names)]},
        replay.joint.select_days(clocks, ORIGIN, EXECUTION),
        releases, tape, halts, trade_keys, universe, files,
    )
    methods = {}
    with localcontext() as context:
        context.prec = 40
        for name in METHODS:
            case = {'name': name, 'allocation': name, 'frequency': 'monthly'}
            weights = {ORIGIN: {'ids': names, **fits[name]}}
            trace, audit, *_ = replay.replay(case, weights, first_trade_inputs, first_trade_settings, path, profile)
            summary, orders, fills, ledger = trace
            mutation = fills[0][:2] if fills else None
            if mutation is not None:
                altered, *_ = replay.replay(case, weights, first_trade_inputs, first_trade_settings, path, profile,
                                            mutation=mutation)
                assert altered[1][0] == orders[0] and altered[3][0] == ledger[0]
                assert not any(row[:2] == mutation for row in altered[2])
            methods[name] = {
                'positive_target_weights': int(np.count_nonzero(fits[name]['weights'] > 1e-10)),
                'total_equity_target_weight': round(float(fits[name]['weights'].sum()), 10),
                'orders': sum(len(row[2]) for row in orders),
                'fills': len(fills),
                'refusals': summary['refusals'],
                'stop': summary['unknown'],
                'independent_nav_marks': audit['independent_daily_nav_marks'],
                'maximum_nav_reconciliation_error_usd': audit['maximum_nav_error_usd'],
                'fees_usd': audit['fees_usd'],
                'future_quote_mutation_checked': [str(value) for value in mutation] if mutation else None,
                'orders_sha256': ledger_hash(orders),
                'fills_sha256': ledger_hash(fills),
                'daily_marks_sha256': ledger_hash(ledger),
            }
    ledger_inputs, ledger_code = replay.joint.stage_receipts(files)
    fit_files = (released.ADMISSIONS, released.BARS, released.WINDOWS, released.MANIFEST,
                 replay.PROTOCOL, ROOT / plan['s06_protocol'], ROOT / plan['path_protocol'],
                 replay.s06_scenarios.CALENDAR)
    modules = (released, replay, replay.s06_paths, replay.s06_scenarios, replay.path_allocation,
               replay.allocation, replay.risk)
    return {
        'status': 'wide_replay_first_trade_check',
        'scope': 'One dated development decision and its conditional nominal execution. The profile rows diagnose fixed targets on the design paths.',
        'signal': str(ORIGIN),
        'execution_session': str(EXECUTION),
        's02_rows': s02_count,
        's04_signal_rows': len(signal),
        'shared_rows_before_history_screen': shared_count,
        'roster': list(names),
        'price_history_first_session': str(history_first.date()),
        'price_history_closes': len(history),
        'price_history_sha256': sha256(history.tobytes()).hexdigest(),
        'future_history_mutation_checked': True,
        'parameters': {
            'initial_usd': settings['initial_capital_usd'],
            'fee_bps_per_side': settings['commission_bps_per_side'],
            'limit_band': settings['limit_band'],
            'whole_shares': True,
        },
        'profile': plan['common_profile'],
        'design': {
            'paths': path['selection_paths'],
            'seed': plan['seed'],
            'draws_sha256': fits['kelly']['sample_digest'],
            'kelly_fixed_target_residuals': kelly_design,
        },
        'fixed_target_evaluation': {'paths': path['evaluation_paths'], 'seed': plan['evaluation_seed']},
        'methods': methods,
        'inputs': [*ledger_inputs, *map(file_info, fit_files)],
        'code': [*ledger_code, *(file_info(Path(module.__file__)) for module in modules), file_info(Path(__file__))],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Compare with the checked-in report')
    parser.add_argument('--output', type=Path, default=OUT)
    args = parser.parse_args()
    payload = json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        if args.output.read_text(encoding='utf-8') != payload:
            parser.exit(1, 'Wide first-trade report differs\n')
        print('PASS: wide first-trade report reproduced')
    else:
        args.output.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()
