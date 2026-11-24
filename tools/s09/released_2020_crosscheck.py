"""Replay all 11 archived arms from released S02 causal windows."""

import hashlib
import json
from argparse import ArgumentParser
from decimal import localcontext
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import conditional_path_2020 as replay
from tools.stage_close.s03 import ROOT, file_info, load_json


RELEASE = ROOT / "research/data_foundation"
DAILY_RELEASE = RELEASE / "s02_daily"
ADMISSIONS = RELEASE / "s02/admissions.parquet"
BARS = DAILY_RELEASE / "development_warmup_closes.parquet"
WINDOWS = DAILY_RELEASE / "development_signal_windows.parquet"
MANIFEST = DAILY_RELEASE / "manifest.json"
DEFAULT_OUTPUT = ROOT / "research/completion/released_2020_crosscheck.json"
REPLAY_TABLES = ("daily", "orders", "fills")


def month_inputs(signal, day, history_size, releases, bars, sessions):
    signal_at = signal.signal_at_utc.min()
    admission = releases.loc[releases.signal_date.eq(day)]
    names = admission.loc[:, ["security_id", "provider_ticker"]]
    assert admission.security_id.is_unique and admission.provider_ticker.is_unique
    for column in ("membership_available_at_utc", "ticker_known_at_utc", "cusip_known_at_utc"):
        assert admission[column].le(signal_at).all()
    eligible = admission.set_index(["security_id", "provider_ticker"]).first_session
    index = sessions.loc[:day].tail(history_size).index
    assert len(index) == history_size and index[-1] == day
    assert sessions.loc[index, "daily_bar_available_at_utc"].le(signal_at).all()
    names = names.loc[eligible.le(index[0]).to_numpy()]
    data = bars.loc[bars.session_date.isin(index) & bars.provider_ticker.isin(names.provider_ticker)
                    & bars.assumed_available_at_utc.le(signal_at)]
    counts = data.groupby("provider_ticker").source.nunique()
    usable = data.loc[data.provider_ticker.isin(counts[counts == 1].index)]
    prices = usable.pivot(index="session_date", columns="provider_ticker", values="adjusted_close_archive")
    matrix = prices.reindex(index=index, columns=names.provider_ticker)
    matrix = matrix.where(np.isfinite(matrix) & matrix.gt(0))
    return names, matrix


def compare_trace(case, trace, daily, reference):
    table = {
        'daily': pd.DataFrame(daily).astype(str),
        'orders': pd.DataFrame(
            ((d, key, qty, limit) for d, _, orders in trace[1] for key, qty, limit in orders),
            columns=['signal_date', 'security_id', 'quantity', 'limit_usd'],
        ).astype(str),
        'fills': pd.DataFrame(trace[2], columns=['date', 'security_id', 'quantity', 'price_usd', 'fee_usd']).astype(str),
    }
    result = {}
    for key, actual in table.items():
        expected = reference[key].loc[reference[key].case.eq(case)].drop(columns='case').reset_index(drop=True)
        result[key] = {'reference_rows': len(expected), 'computed_rows': len(actual), 'identical': actual.equals(expected)}
        if not actual.equals(expected) and actual.shape == expected.shape:
            result[key]['mismatched_rows'] = int(actual.ne(expected).any(axis=1).sum())
    return result


def run():
    plan = load_json(replay.PROTOCOL)
    settings = load_json(ROOT / plan['s04_protocol'])
    rule = load_json(ROOT / plan['s06_protocol'])
    path = load_json(ROOT / plan['path_protocol'])
    profile = path['profiles'][plan['common_profile']]
    inputs, _, _ = replay.joint.study_inputs(settings)
    manifest = load_json(MANIFEST)
    assert [file_info(BARS), file_info(WINDOWS)] == manifest['outputs']
    assert file_info(ADMISSIONS) in manifest['inputs']
    first, last = pd.Timestamp(plan['first_session']), pd.Timestamp(plan['last_signal'])
    archived = pd.read_csv(replay.OUT / 'weights.csv', parse_dates=['signal_date'])
    archived_risk = pd.read_csv(replay.OUT / 'scenario_diagnostics.csv', parse_dates=['signal_date'])
    reference = {key: pd.read_csv(replay.OUT / f'{key}.csv', dtype=str, keep_default_na=False)
                 for key in REPLAY_TABLES}
    reference_outputs = [file_info(replay.OUT / f'{key}.csv')
                         for key in (*REPLAY_TABLES, 'weights', 'scenario_diagnostics')]
    reference_report = replay.OUT / 'result.json'
    archived_outputs = load_json(reference_report)['outputs']
    assert all(receipt in archived_outputs for receipt in reference_outputs)
    selection = [('signal_date', '>=', first), ('signal_date', '<=', last)]
    admissions = pd.read_parquet(ADMISSIONS, filters=selection)
    windows = pd.read_parquet(WINDOWS, filters=selection)
    releases = admissions.merge(windows, on=['signal_date', 'security_id', 'provider_ticker'], validate='1:1')
    bars = pd.read_parquet(BARS, filters=[('session_date', '<=', last)])
    sessions = pd.read_csv(replay.s06_scenarios.CALENDAR, usecols=['date', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date')
    sessions['daily_bar_available_at_utc'] = pd.to_datetime(sessions.daily_bar_available_at_utc, utc=True, format='mixed')
    fits = {case['name']: {} for case in plan['cases']}
    coverage = []
    with threadpool_limits(limits=1):
        for i, (day, signal) in enumerate(inputs[2].items()):
            eligible, prices = month_inputs(signal, pd.Timestamp(day), rule['historical_sessions'], releases, bars, sessions)
            histories = {}
            for ranking in ('low_volatility', 'identifier'):
                roster, history = replay.past_roster(signal, eligible, prices, day, rule['historical_sessions'],
                                                     ranking, plan['name_count'])
                reference_case = 'kelly' if ranking == 'low_volatility' else 'path_log_identifier'
                expected = archived.loc[archived.case.eq(reference_case)
                                        & archived.signal_date.eq(pd.Timestamp(day)), 'security_id']
                histories[ranking] = {'roster_matches_in_order': roster == tuple(expected), 'roster': list(roster),
                                      'history_sha256': hashlib.sha256(history.tobytes()).hexdigest()}
                if i == 0:
                    altered = bars.copy()
                    altered.loc[altered.session_date.gt(pd.Timestamp(day)), 'adjusted_close_archive'] = -1
                    mutated = month_inputs(signal, pd.Timestamp(day), rule['historical_sessions'], releases, altered, sessions)
                    alternate_roster, alternate_history = replay.past_roster(
                        signal, *mutated, day, rule['historical_sessions'], ranking, plan['name_count'],
                    )
                    assert roster == alternate_roster
                    np.testing.assert_array_equal(history, alternate_history)
                base_law = replay.blocks(history, rule, recent=False)
                for forecast in ('historical', 'recent_mean'):
                    cases = [case for case in plan['cases'] if case['constitution'] == ranking and case['forecast'] == forecast]
                    if not cases:
                        continue
                    law = replay.blocks(history, rule, recent=True) if forecast == 'recent_mean' else base_law
                    estimated = replay.model_weights(history, (base_law, law), path, profile,
                                                     [case['allocation'] for case in cases], plan['seed'] + i,
                                                     plan['evaluation_seed'] + i)
                    for case in cases:
                        fits[case['name']][day] = {'ids': roster, **estimated[case['allocation']]}
            coverage.append({'date': str(day), 'histories': histories})
            print(f'Fitted {day}', flush=True)

    comparisons = {}
    raw = {}
    with localcontext() as context:
        context.prec = 40
        for case in plan['cases']:
            method = case['name']
            trace, audit, daily, _, weights = replay.replay(case, fits[method], inputs, settings, path, profile)
            computed = pd.DataFrame(weights).set_index(['signal_date', 'security_id']).target_weight.astype(float)
            computed.index = computed.index.set_levels(pd.to_datetime(computed.index.levels[0]), level=0)
            expected = archived.loc[archived.case.eq(method)].set_index(['signal_date', 'security_id']).target_weight
            assert computed.index.equals(expected.index)
            diagnostics = archived_risk.loc[archived_risk.case.eq(method)].set_index('signal_date')
            deltas = []
            for day, fit in fits[method].items():
                observed = diagnostics.loc[pd.Timestamp(day)]
                assert fit['sample_digest'] == observed.design_draws_sha256
                if 'fixed_target_simulated_var' in fit:
                    deltas.append(abs(fit['fixed_target_simulated_var'] - observed.fixed_target_simulated_var))
            comparisons[method] = {
                'replay_tables': compare_trace(method, trace, daily, reference),
                'maximum_weight_abs_delta': float(computed.subtract(expected).abs().max()),
                'design_seed_draws_match': True,
                'maximum_fixed_target_simulated_var_abs_delta': max(deltas, default=None),
                'stop': trace[0]['unknown'],
                'audit': audit,
            }
            raw[method] = trace, daily
            print(method, comparisons[method]['maximum_weight_abs_delta'], comparisons[method]['replay_tables'], flush=True)

        case = next(case for case in plan['cases'] if case['name'] == 'path_log')
        baseline = raw['path_log'][0]
        mutation = next(fill for fill in baseline[2] if fill[2] > 0)[:2]
        altered, *_ = replay.replay(case, fits['path_log'], inputs, settings, path, profile, mutation=mutation)
        assert altered[1][0] == baseline[1][0]
        assert [row for row in altered[3] if row[0] < mutation[0]] == [row for row in baseline[3] if row[0] < mutation[0]]
        assert not any(fill[:2] == mutation for fill in altered[2])

    common = set.intersection(*(set(mark['date'] for mark in daily) for _, daily in raw.values()))
    for method, (trace, daily) in raw.items():
        comparisons[method]['summary'] = replay.collect_case(method, trace, daily, common, replay.D(settings['initial_capital_usd']))
    ledger_inputs, ledger_code = replay.joint.stage_receipts(inputs[-1])
    sources = (ADMISSIONS, BARS, WINDOWS, MANIFEST, replay.PROTOCOL, replay.s06_scenarios.CALENDAR,
               ROOT / plan['s06_protocol'], ROOT / plan['path_protocol'])
    modules = (replay, replay.s06_paths, replay.s06_scenarios, replay.path_allocation,
               replay.allocation, replay.path_feedback, replay.risk)
    exact_tables = {key: all(row['replay_tables'][key]['identical'] for row in comparisons.values())
                    for key in REPLAY_TABLES}
    row_counts = {key: sum(row['replay_tables'][key]['computed_rows'] for row in comparisons.values())
                  for key in REPLAY_TABLES}
    result = {'status': 'released_data_crosscheck', 'original_frozen_archive_verification': False,
              'source_receipts': [*map(file_info, sources), *ledger_inputs],
              'reference_receipts': [file_info(reference_report), *reference_outputs],
              'code_receipts': [*ledger_code, *(file_info(Path(module.__file__)) for module in modules)],
              'counts': {'arms': len(comparisons), 'signals': len(coverage), 'common_marks': len(common), **row_counts},
              'exact_tables': exact_tables, 'signals': coverage, 'results': comparisons,
              'future_history_mutation_checked': ['low_volatility', 'identifier'],
              'future_execution_quote_mutation_checked': [str(value) for value in mutation]}
    return result


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--output', default=DEFAULT_OUTPUT, type=Path)
    cli.add_argument('--check', action='store_true', help='Compare replay against the existing output file')
    args = cli.parse_args()
    result = json.dumps(run(), indent=2, ensure_ascii=False, default=str) + '\n'
    if args.check:
        assert args.output.read_text(encoding='utf-8') == result, args.output
        print(f'Reproduced {args.output}')
    else:
        args.output.write_text(result, encoding='utf-8')


if __name__ == '__main__':
    main()
