"""Собрать проверяемые итоги из двух локальных журналов."""

from argparse import ArgumentParser
from decimal import Decimal as D, ROUND_HALF_UP
import gzip
from hashlib import sha256
import json
from pathlib import Path


def rounded(amount, places='0.01'):
    return str(D(amount).quantize(D(places), rounding=ROUND_HALF_UP))


def case_summary(case):
    exit_result = case['hypothetical_exit']
    return {
        'real_mark_usd': rounded(case['terminal_real_usd']),
        'real_exit_usd': rounded(exit_result['real_net_nav_usd']) if exit_result else None,
        'goal_shortfall_usd': rounded(max(D(0), D(150000) - D(case['terminal_real_usd']))),
        'goal_met': case['goal_met'],
        'max_flow_neutral_drawdown_pct': rounded(D(case['flow_neutral_drawdown']) * 100),
        'mean_spy_fraction_pct': rounded(D(case['mean_equity_fraction']) * 100),
        'nominal_fees_usd': rounded(case['broker_fees_usd']),
        'nominal_terminal_dividend_receivable_usd': rounded(case['days'][-1]['dividend_receivable']),
        'conditional_fills': len(case['fills']),
        'execution_misses': case['execution_failures'],
        'signals_with_notional_projection_clipped': sum(bool(o.get('notional_clipped')) for o in case['orders']),
        'signals_with_wealth_projection_clipped': sum(bool(o.get('projected_wealth_clipped')) for o in case['orders']),
    }


def compact_sensitivity(stresses):
    scenarios = {}
    for name, levels in stresses.items():
        scenarios[name] = {
            level: {
                'real_mark_usd': rounded(row['real_mark_usd']),
                'nominal_fees_usd': rounded(row['fee_usd']),
                'drawdown_pct': rounded(D(row['drawdown']) * 100),
                'execution_misses': row['actual_order_misses'],
                'budget_left_after_first_three_signals': row['budget_left_after_first_three_signals'],
                'remaining_signals_outside_budget': row['remaining_signals_outside_budget'],
            }
            for level, row in levels.items()
        }
    return scenarios


def summarize(folder):
    windows = {}
    for label in ('2016_2018', '2019_2021'):
        payload = gzip.decompress((folder / f'{label}.json.gz').read_bytes())
        run = json.loads(payload)
        assert run['cases']['cash']['goal_met'] is False
        windows[label] = {
            'first': run['first'], 'end': run['end'], 'closes': run['closes'],
            'nominal_contributions_usd': run['cases']['cash']['nominal_contributions'],
            'real_contributions_usd': rounded(run['cases']['cash']['real_deposits_usd']),
            'inputs_sha256': run['inputs_sha256'],
            'journal_payload_sha256': sha256(payload).hexdigest(),
            'synthetic_dp_initial_goal_chances': run['synthetic_goal_probability_if_exact_model'],
            'cases': {name: case_summary(case) for name, case in run['cases'].items()},
            'sensitivity': {name: compact_sensitivity(row) for name, row in run['sensitivity'].items()},
        }
    return {
        'protocol_sha256': run['protocol_sha256'],
        'model_source_sha256': run['model_source_sha256'],
        'synthetic_model_sha256': run['synthetic_model_sha256'],
        'windows': windows,
    }


if __name__ == '__main__':
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('journals', type=Path)
    cli.add_argument('--check', type=Path)
    args = cli.parse_args()
    summary = json.dumps(summarize(args.journals), indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert summary == args.check.read_text()
    else:
        print(summary, end='')
