"""Reproduce the existing SPY/SHY proxy law at the 2020 S09 trial origin."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform

import numpy as np
import pandas as pd
import scipy
from threadpoolctl import threadpool_limits

from tools.s08 import risk
from tools.s09 import dynamic_cushion as policy, goals_cushion_paths as generator
from tools.s09 import goals_policy
from tools.stage_close.s03 import file_info, load_json


ORIGIN = '2019-12-31'
SALE_SETTLEMENT_SESSIONS = 3
CONFIDENCE = .95
ALPHA = .99


def summarize(prices, past, rule, delay, dynamic):
    outcome = policy.replay(
        prices, np.ones(rule['sessions']), past, rule,
        dynamic=dynamic, delay=delay, settlement=SALE_SETTLEMENT_SESSIONS,
    )
    losses = outcome['loss']
    assert losses.shape == (rule['annual_sample_count'],) and np.isfinite(losses).all()
    result = policy.scenario_stats(outcome, rule)
    bounds = risk.quantile_bounds(losses, ALPHA, CONFIDENCE)
    assert result['var99_upper'] == bounds.upper_one_sided
    return {
        **result,
        'terminal_limit_exceedance_count': int(np.count_nonzero(losses > rule['annual_loss_limit_usd'])),
        'cushion_breach_path_count': int(np.count_nonzero(outcome['cushion_breach_days'])),
        'var99_one_sided_95_interval_usd': [None, bounds.upper_one_sided],
        'var99_two_sided_95_interval_usd': [bounds.lower, bounds.upper],
    }


def run():
    rule = load_json(policy.PROTOCOL)
    data, receipts = generator.load_joint_inputs(through=ORIGIN)
    assert data['dates'][-1] == ORIGIN and rule['sessions'] == generator.HORIZON == 252
    past_count = rule['reference_volatility_sessions'] + 1
    past = data['levels'][-past_count:, 0]
    assert len(past) == past_count and data['assets'][:2] == ('SPY', 'SHY')
    coverage = generator.source_coverage(data, ORIGIN)
    law_results = {}
    with threadpool_limits(limits=1):
        for law in ('all', 'crisis'):
            prices, markers = generator.draw_annual_windows(
                data, ORIGIN, law, rule['annual_sample_count'], rule['seed'],
            )
            assert markers['latest_sampled_close'] <= ORIGIN
            if law == 'crisis':
                assert np.all(markers['source_max_drawdowns'] >= generator.STRESS_DRAWDOWN)
            prices = prices[:, :, :2]
            prices.flags.writeable = False
            law_results[law] = {
                'latest_sampled_close': markers['latest_sampled_close'],
                'distinct_sampled_window_starts': int(np.unique(markers['market_starts']).size),
                'paired_results': [
                    {'execution_lag_sessions': lag,
                     'fixed': summarize(prices, past, rule, lag, False),
                     'dynamic': summarize(prices, past, rule, lag, True)}
                    for lag in (1, 3)
                ],
            }

    script = Path(__file__)
    code = [row for row in receipts if row['path'].startswith('tools/')]
    code.extend(file_info(Path(module.__file__)) for module in (policy, goals_policy, risk))
    return {
        'id': 's09-spy-shy-proxy-2019-12-31-diagnostic',
        'scope': 'Model-based proxy with SPY and SHY only. Does not estimate broad nominal stock basket risk.',
        'basis': 'Existing dynamic_cushion policy and goals_cushion_paths generator at additional presample cutoff.',
        'origin': ORIGIN,
        'horizon_sessions': rule['sessions'],
        'sampling': 'One intact synchronous 252-session historical window per draw, with replacement.',
        'overlap_note': 'Distinct source windows overlap. The model draws are iid conditional on the chosen window law.',
        'source_coverage': coverage,
        'simulation_draw_seed_by_law': {law: rule['seed'] for law in law_results},
        'simulation_draws_per_law': rule['annual_sample_count'],
        'volatility_reference_closes': past_count,
        'volatility_reference_first_close': str(data['dates'][-past_count]),
        'paired_control': 'Same immutable paths, limits, settlement, fees and withdrawals. Change only the equity-budget rule.',
        'policy_selection_or_tuning': False,
        'prices': 'SPY adjusted close and SHY NAV total return. No additional dividend credit or observed volume gate.',
        'cash_interest': 0,
        'sale_settlement_sessions': SALE_SETTLEMENT_SESSIONS,
        'initial_usd': rule['initial_usd'],
        'configured_terminal_loss_limit_usd': rule['annual_loss_limit_usd'],
        'observed_loss_in_simulation': 'Initial capital minus final NAV minus actual withdrawals.',
        'loss_limit_breach': 'Terminal loss strictly greater than the USD loss limit.',
        'cushion_breach': 'At least one modeled close strictly below the withdrawal-adjusted floor.',
        'crisis_filter': 'Historical SPY peak-to-trough drawdown at least 10%; unrelated to the USD portfolio loss limit.',
        'separate_joint_stress': 'Deterministic double-gap stress has no probability assignment or contribution to modeled VaR.',
        'interval_scope': 'Order-statistic confidence bounds concern Monte Carlo sampling under the specified law only.',
        'quantile_probability': ALPHA,
        'quantile_confidence': CONFIDENCE,
        'law_results': law_results,
        'input_hashes': [file_info(policy.PROTOCOL), *(row for row in receipts if row not in code)],
        'code_hashes': [*code, {'path': script.name, 'bytes': script.stat().st_size,
                                'sha256': sha256(script.read_bytes()).hexdigest()}],
        'runtime': {'python': platform.python_version(), 'numpy': np.__version__,
                    'pandas': pd.__version__, 'scipy': scipy.__version__},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--output', type=Path)
    group.add_argument('--check', type=Path)
    args = parser.parse_args()
    content = json.dumps(run(), indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.write_text(content, encoding='utf-8')
    elif args.check:
        if args.check.read_text(encoding='utf-8') != content:
            parser.exit(1, 'Diagnostic differs from the saved JSON.\n')
        print('PASS: exact proxy VaR diagnostic JSON')
    else:
        print(content, end='')


if __name__ == '__main__':
    main()
