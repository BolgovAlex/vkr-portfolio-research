"""Independently verify the published annual policy pilot's paths, cash timing and risk arithmetic."""

import argparse
from decimal import Decimal
from gzip import decompress
import json
from math import ceil
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s09 import m05_joint_tape, m05_policy_year as annual
from tools.stage_close.s03 import ROOT, file_info, load_json

ARCHIVE = annual.OUT / 'result.json.gz'
SUMMARY = annual.OUT / 'summary.json'
OUT = annual.OUT / 'independent_audit.json'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
CAPITAL = 100_000
PROFILES = {'moderate': (0.95, 25_000), 'conservative': (0.99, 10_000)}
METHODS = ('cash', 'equal', 'markowitz', 'kelly', 'markowitz_quarterly')


def audit_joint_path(source, starts, width, days, horizon):
    actual = annual.draw_scenario(source, starts, width, days)
    observed = np.concatenate([np.arange(start + 1, start + width + 1) for start in starts])
    gross = source.prices[observed] / source.prices[observed - 1]
    nominal = np.vstack([source.prices[-1], source.prices[-1] * gross.cumprod(axis=0)])
    np.testing.assert_allclose(actual.prices, nominal.round(2), atol=1e-10, rtol=0)
    cash = np.zeros_like(nominal)
    column = {sid: k for k, sid in enumerate(source.names)}
    event_count = 0
    for step, source_index in enumerate(observed, start=1):
        applied = actual.events.get(days[step], {})
        expected = {event.key: event for event in source.events if event.ex_index == source_index}
        assert applied.keys() == expected.keys()
        for sid, event in expected.items():
            k = column[sid]
            cash[step, k] = float(event.amount) * nominal[step - 1, k] / source.prices[source_index - 1, k]
            assert abs(cash[step, k] - float(applied[sid].cash_usd)) < 1e-11
            assert applied[sid].payable_on.date() == days[step + event.pay_lag]
            event_count += 1
    signal_gross = (actual.prices[1:] + cash[1:]) / actual.prices[:-1]
    expected_levels = source.history[-1] * signal_gross.cumprod(axis=0)
    actual_levels = annual.policy_levels(source, actual, days[:horizon + 1])
    rebuilt = actual_levels[len(source.history):]
    np.testing.assert_allclose(rebuilt, expected_levels, rtol=2e-14, atol=2e-14)
    return event_count, float(np.max(np.abs(rebuilt - expected_levels)))


def audit_trace(case, horizon, signal_dates):
    assert case['completed'] and case['stop'] is None
    assert [row['date'] for row in case['decisions']] == signal_dates
    nav = np.asarray(case['nav_usd'], dtype=float)
    assert len(nav) == horizon + 1 and nav[0] == CAPITAL
    assert np.isfinite(nav).all() and (nav > 0).all()
    assert Decimal(case['max_independent_nav_error_usd']) < Decimal('1e-22')
    return nav


def audit_tail(sample, protocol):
    rows = sample['paths']
    checks = contrasts = 0
    for profile, (alpha, limit) in PROFILES.items():
        summaries = sample['stats'][profile]
        losses = {}
        for method in METHODS:
            published = summaries[method]
            nav = np.array([row['profiles'][profile][method]['nav_usd'] for row in rows])
            loss = CAPITAL - nav[:, -1]
            losses[method] = loss
            assert published['n_paths'] == len(nav) == protocol['paths_per_seed'] == 4
            assert ceil(alpha * len(nav)) == len(nav)
            # A top-order quantile and empirical ES both reduce to the maximum here.
            np.testing.assert_allclose([published['empirical_var'], published['expected_shortfall']],
                                       [max(loss), max(loss)], rtol=1e-12, atol=1e-9)
            assert 1 - alpha ** len(nav) < .95
            assert published['quantile_upper_one_sided'] == '+infinity'
            assert published['terminal_exceedances'] == int((loss > limit).sum())
            assert published['floor_touches'] == int((nav <= CAPITAL - limit).any(axis=1).sum())
            drawdowns = (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
            np.testing.assert_allclose([published['worst_max_drawdown'], published['mean_max_drawdown']],
                                       [drawdowns.max(), drawdowns.mean()], rtol=1e-12, atol=1e-12)
            assert published['status'] == 'limit_not_confirmed_in_this_scenario_sample'
            checks += 1
        rng = np.random.default_rng(protocol['bootstrap_seed'])
        sampled = rng.integers(len(rows), size=(protocol['bootstrap_paths'], len(rows)))
        reference = losses['markowitz']
        for name, paired in summaries['paired_vs_monthly_markowitz'].items():
            loss = losses[name]
            resampled = loss[sampled].max(axis=1) - reference[sampled].max(axis=1)
            np.testing.assert_allclose([paired['mean_loss_difference_usd'], paired['es_difference_usd']],
                                       [(loss - reference).mean(), loss.max() - reference.max()],
                                       rtol=1e-12, atol=1e-9)
            np.testing.assert_allclose(paired['conditional_es_bootstrap_interval_usd'],
                                       np.quantile(resampled, [.025, .975]), rtol=1e-12, atol=1e-9)
            contrasts += 1
    return checks, contrasts


def run():
    result = json.loads(decompress(ARCHIVE.read_bytes()))
    summary = load_json(SUMMARY)
    protocol = load_json(annual.PROTOCOL)
    source = m05_joint_tape.load()
    horizon = protocol['horizon']
    extra = max(event.pay_lag for event in source.events)
    calendar = pd.read_csv(CALENDAR, usecols=['date']).date.tolist()
    first = calendar.index(protocol['origin'])
    days = pd.to_datetime(calendar[first:first + horizon + extra + 1]).date
    signals = [str(days[index]) for index in range(horizon)
               if index == 0 or days[index].month != days[index + 1].month]
    assert result['end'] == str(days[horizon]) and len(signals) == 12
    assert result['security_ids'] == list(source.names)
    path_count = cash_count = policy_count = tails = paired_contrasts = 0
    error = 0.0
    for sample in result['samples']:
        width = sample['block_width']
        valid_starts = len(source.prices) - width
        assert sample['source_starts'] == valid_starts and horizon % width == 0
        rng = np.random.default_rng(sample['seed'] + width)
        starts = rng.integers(valid_starts, size=(protocol['paths_per_seed'], horizon // width))
        np.testing.assert_array_equal(starts, [path['starts'] for path in sample['paths']])
        for path in sample['paths']:
            count, difference = audit_joint_path(source, path['starts'], width, days, horizon)
            cash_count += count
            error = max(error, difference)
            path_count += 1
            for methods in path['profiles'].values():
                for name, case in methods.items():
                    nav = audit_trace(case, horizon, signals)
                    if name == 'cash':
                        assert (nav == CAPITAL).all() and not case['fills']
                    policy_count += 1
        checked_tails, checked_contrasts = audit_tail(sample, protocol)
        tails += checked_tails
        paired_contrasts += checked_contrasts
    assert path_count == summary['outer_annual_paths'] and policy_count == summary['complete_policy_years']

    stress = {}
    for profile, methods in result['designed_stress']['profiles'].items():
        stress[profile] = {}
        for name, case in methods.items():
            nav = audit_trace(case, horizon, signals)
            loss = CAPITAL - nav[-1]
            np.testing.assert_allclose(loss, summary['deterministic_stress']['risk'][profile][name]['loss_usd'],
                                       rtol=1e-12, atol=1e-9)
            max_drawdown = (1 - nav / np.maximum.accumulate(nav)).max()
            stress[profile][name] = {'terminal_loss_usd': round(float(loss), 6),
                                     'max_drawdown': round(float(max_drawdown), 9)}
    assert all(row['cash']['terminal_loss_usd'] == 0 for row in stress.values())
    causal = result['future_execution_perturbation']
    assert all(causal[field] for field in ('orders_preserved', 'prior_signal_draws_preserved', 'prior_nav_preserved'))
    return {
        'scope': 'Arithmetic and timing cross-check of the fixed 12-issue policy pilot. It does not certify broad policy VaR.',
        'synchronized_source_paths_checked': path_count, 'dividend_entitlement_and_credit_dates_checked': cash_count,
        'complete_policy_years_checked': policy_count, 'empirical_risk_reports_checked': tails,
        'paired_bootstrap_contrasts_checked': paired_contrasts, 'signal_dates': signals, 'final_close': result['end'],
        'maximum_numeric_rolling_total_return_difference': error,
        'reported_causal_prefix_check_present': causal,
        'two_gap_stress_recomputed': stress,
        'inputs': [file_info(path) for path in (ARCHIVE, SUMMARY, annual.PROTOCOL, m05_joint_tape.OUT, CALENDAR)],
        'code': file_info(Path(__file__)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    payload = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text(encoding='utf-8') == payload
    else:
        OUT.write_text(payload, encoding='utf-8')
    print(result['synchronized_source_paths_checked'], result['complete_policy_years_checked'],
          result['empirical_risk_reports_checked'])


if __name__ == '__main__':
    main()
