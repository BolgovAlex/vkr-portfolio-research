"""Replay fixed and dynamic equity weights on precommitted stock-bond shocks."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from itertools import product
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import scipy

from tools.s09 import dynamic_cushion, goals_cushion_paths, goals_policy
from tools.stage_close import s03


OUT = s03.ROOT / 'research/goal_based_portfolio/joint_stress'
PROTOCOL = OUT / 'protocol.json'
PROTOCOL_HASH = 'fb3197c4c037df470ca05297253ebd9e41c6fa72cb3d74f363577bf31b2cd246'
BASE_HASH = '62fa95499c3ee2c78eb1df5cb8687cc07351bcb679556c8bba2d74566980b538'
METHODS = ('fixed', 'dynamic')
PREFIXES = (
    ('flat', 'joint_ramp', 42),
    ('flat', 'joint_gap', 63),
    ('joint_ramp', 'joint_ramp_recovery', 64),
    ('joint_gap', 'joint_two_gaps', 64),
)


def stress_prices(scenario, sessions):
    knots = np.asarray(scenario['knots'], dtype=float)
    knot_days = knots[:, 0]
    assert knot_days[0] == 0 and knot_days[-1] == sessions
    assert (np.diff(knot_days) > 0).all() and (knots[:, 1:] > 0).all()
    days = np.arange(sessions + 1)
    return np.column_stack([
        np.exp(np.interp(days, knot_days, np.log(prices))) for prices in knots[:, 1:].T
    ])


def reference_history(rule, cutoff):
    market = goals_cushion_paths.MARKET
    market_input = s03.file_info(market)
    assert market_input in s03.load_json(goals_cushion_paths.MARKET_MANIFEST)['outputs']
    observations = goals_cushion_paths.series_rows(market, ('adjusted_close',), cutoff)
    used = list(observations)[-(rule['reference_volatility_sessions'] + 1):]
    assert len(used) == rule['reference_volatility_sessions'] + 1 and used[-1][0] == cutoff
    history = pd.DataFrame({'date': [day for day, _ in used], 'SPY': [quote[0] for _, quote in used]})
    assert np.isfinite(history.SPY).all() and (history.SPY > 0).all()
    return history


def run_stresses(protocol, rule, history):
    delays = protocol['execution_delays']
    prices = {scenario['id']: stress_prices(scenario, rule['sessions']) for scenario in protocol['scenarios']}
    np.testing.assert_array_equal(prices['equity_only_ramp'][:, 0], prices['joint_ramp'][:, 0])
    cash = np.ones(rule['sessions'])
    rows, traces = [], {}
    for case, delay, method in product(prices, delays, METHODS):
        quotes = prices[case]
        output = dynamic_cushion.replay(
            quotes, cash, history.SPY.to_numpy(), rule, dynamic=method == 'dynamic',
            delay=delay, settlement=protocol['settlement'], trace=True,
        )
        trace = output.pop('trace').assign(
            scenario=case, delay=delay, method=method, spy_index=quotes[:, 0], shy_index=quotes[:, 1],
        )
        trace['equity_units'] = trace.equity_value / trace.spy_index
        trace['fund_units'] = trace.fund_value / trace.shy_index
        traces[case, delay, method] = trace
        row = {key: value.item() for key, value in output.items()}
        paid = trace.cumulative_paid.iloc[-1]
        assert np.isclose(row['loss'], rule['initial_usd'] - trace.nav.iloc[-1] - paid)
        assert np.isclose(row['terminal_net'], trace.nav.iloc[-1] - trace.arrears.iloc[-1])
        assert np.isclose(trace.daily_fees.sum(), row['fees'])
        assert np.isclose(row['turnover'] * rule['fee'], row['fees'])
        assert np.isclose(paid + trace.arrears.iloc[-1], dynamic_cushion.payout_schedule(rule).sum())
        assert np.isclose((1 - trace.unit_nav / trace.unit_nav.cummax()).max(), row['drawdown'])
        if case in ('joint_gap', 'joint_two_gaps'):
            rows_after_gap = trace.loc[(trace.day > 64) & (trace.equity_units.diff() < -1e-7), 'day']
            first_sell = int(rows_after_gap.iloc[0]) if not rows_after_gap.empty else None
        else:
            first_sell = None
        rows.append(dict(scenario=case, delay=delay, method=method, **row, paid=paid,
                         exceeds_loss_limit=row['loss'] > rule['annual_loss_limit_usd'],
                         first_equity_sale_after_gap=first_sell))

    for (case_a, case_b, last_day), delay, method in product(PREFIXES, delays, METHODS):
        pd.testing.assert_frame_equal(
            traces[case_a, delay, method].loc[:last_day].drop(columns='scenario'),
            traces[case_b, delay, method].loc[:last_day].drop(columns='scenario'),
            check_exact=True,
        )
    gap = traces['joint_two_gaps', 1, 'dynamic']
    assert gap.loc[64, 'pending_equity_units'] < 0 and gap.loc[64, 'next_execution'] == 65
    assert gap.loc[65, 'spy_index'] < gap.loc[64, 'spy_index'] * (1 - rule['price_limit'])
    np.testing.assert_allclose(gap.loc[65, 'equity_units'], gap.loc[64, 'equity_units'], rtol=0, atol=1e-8)

    summary = pd.DataFrame(rows)
    fixed = summary[summary.method == 'fixed'].set_index(['scenario', 'delay'])
    dynamic = summary[summary.method == 'dynamic'].set_index(['scenario', 'delay'])
    metrics = ['loss', 'terminal_net', 'shortfall', 'drawdown', 'fees', 'turnover', 'paid_on_time']
    pairs = (dynamic[metrics] - fixed[metrics]).add_prefix('dynamic_minus_fixed_').reset_index()
    accounting = pd.concat(traces.values(), ignore_index=True)
    return {
        'reference_spy.csv': history,
        'summary.csv': summary,
        'pairs.csv': pairs,
        'daily.csv': accounting,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='Verify hashes and replay without writing')
    args = parser.parse_args()
    manifest_path = OUT / 'result.json'
    assert s03.file_info(PROTOCOL)['sha256'] == PROTOCOL_HASH
    protocol = s03.load_json(PROTOCOL)
    policy_path = s03.ROOT / protocol['base_policy']
    assert s03.file_info(policy_path)['sha256'] == BASE_HASH
    rule = s03.load_json(policy_path)
    started = datetime.now(timezone.utc)
    history = reference_history(rule, protocol['input_cutoff'])
    outputs = run_stresses(protocol, rule, history)
    serialized = {
        name: frame.to_csv(index=False, float_format='%.12g', lineterminator='\n').encode('utf-8')
        for name, frame in outputs.items()
    }

    if args.check:
        manifest = s03.load_json(manifest_path)
        for receipt in (*manifest['inputs'], *manifest['outputs']):
            assert s03.file_info(s03.ROOT / receipt['path']) == receipt, receipt['path']
        for name, content in serialized.items():
            assert (OUT / name).read_bytes() == content, name
        print('PASS input/output hashes, 24 replays, 16 prefix comparisons, rejected delayed sell')
        return

    if any(path.exists() for path in [manifest_path, *(OUT / name for name in serialized)]):
        parser.error('Existing run files are preserved. Use --check to reproduce without writing.')
    for name, content in serialized.items():
        (OUT / name).write_bytes(content)
    source_paths = [Path(__file__), *(Path(module.__file__) for module in
                    (dynamic_cushion, goals_cushion_paths, goals_policy, s03))]
    inputs = [PROTOCOL, policy_path, goals_cushion_paths.MARKET, goals_cushion_paths.MARKET_MANIFEST,
              *source_paths]
    receipts = [s03.file_info(path) for path in inputs]
    s03.save_json(manifest_path, {
        'run_id': protocol['id'], 'status': 'completed', 'question_id': protocol['question'],
        'reason_for_run': 'Test positive stock-bond downside dependence and close-to-close gap risk.',
        'stage': protocol['stage'], 'protocol_id': protocol['id'],
        'code_version_or_hash': s03.file_info(Path(__file__))['sha256'],
        'data_period': [history.date.iloc[0], history.date.iloc[-1]], 'fit_label_cutoff': None,
        'configuration': {'protocol_sha256': PROTOCOL_HASH, 'base_policy_sha256': BASE_HASH,
                          'volatility_per_session': float(np.diff(np.log(history.SPY)).std(ddof=1)),
                          'python': platform.python_version(), 'numpy': np.__version__,
                          'pandas': pd.__version__, 'scipy': scipy.__version__},
        'seed': None, 'started_at': started.isoformat(), 'ended_at': datetime.now(timezone.utc).isoformat(),
        'input_hashes': {receipt['path']: receipt['sha256'] for receipt in receipts},
        'inputs': receipts,
        'outputs': [s03.file_info(OUT / name) for name in outputs],
        'metrics': {'scenarios': len(protocol['scenarios']), 'replays': len(outputs['summary.csv']),
                    'daily_rows': len(outputs['daily.csv'])},
        'errors': [],
        'review': {
            'reviewer': 'Executable consistency checks',
            'checks': ['16 exact shared-prefix comparisons', 'day 65 delayed equity sell rejected',
                       'accounting, payout, fees and drawdown checks for all replays'],
            'evidence': ['summary.csv', 'daily.csv', 'pairs.csv', 'reference_spy.csv'],
            'unresolved': ['Deterministic proxy stress; no tail probability or nominal fill validation.'],
        },
        'student_decision': None, 'supersedes': None,
    })
    print('PASS 24 replays, 16 prefix comparisons, rejected delayed sell')


if __name__ == '__main__':
    main()
