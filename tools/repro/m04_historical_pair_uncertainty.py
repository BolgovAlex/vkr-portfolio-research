"""Exact descriptive block-bootstrap of the saved M04 historical comparison."""

import argparse
import csv
import json
from datetime import date
from decimal import Decimal
from hashlib import sha256
from itertools import product
from pathlib import Path

from tools.repro.m04_forecast_uncertainty import quantile

ROOT = Path(__file__).resolve().parents[2]
PAIR = ROOT / 'research/completion/m04_historical_forecast_pair'
S05 = ROOT / 'research/stages/s05/final'
OUTPUT = PAIR / 'uncertainty.json'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def exact_interval(values, block_months):
    n = len(values)
    assert n % block_months == 0
    blocks = [sum(values[(start + offset) % n] for offset in range(block_months))
              for start in range(n)]
    distribution = sorted(sum(sample) / n for sample in product(blocks, repeat=n // block_months))
    interval = [quantile(distribution, Decimal(p)) for p in ('0.025', '0.975')]
    return {
        'block_months': block_months,
        'blocks_per_resample': n // block_months,
        'equal_probability_ordered_resamples': len(distribution),
        'percentile_interval_95': [str(value) for value in interval],
        'interval_includes_zero': interval[0] <= 0 <= interval[1],
    }


def run():
    metrics_path = PAIR / 'metrics_by_month.csv'
    protocol_path = PAIR / 'protocol.json'
    summary_path = PAIR / 'summary.json'
    contract_path = S05 / 'transfer_contract.json'
    s05_protocol_path = S05 / 'protocol.json'
    summary = json.loads(summary_path.read_text())
    protocol = json.loads(protocol_path.read_text())
    contract = json.loads(contract_path.read_text())
    assert protocol == summary['protocol']
    assert digest(metrics_path) == summary['metrics_csv_sha256']
    assert contract['main_gate_passed'] is False
    assert protocol['scope_flags']['no_reserved_outcomes'] is True
    with metrics_path.open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    dates = [date.fromisoformat(row['signal_date']) for row in rows]
    assert len(rows) == summary['evaluation_months'] == summary['rank_ic_paired_months'] == 12
    assert dates == sorted(set(dates))
    assert all((b.year - a.year) * 12 + b.month - a.month == 1 for a, b in zip(dates, dates[1:]))
    assert sum(int(row['common_labels']) for row in rows) == summary['coverage']['common_labels'] == 2543
    fields = {
        'historical_minus_ml_centered_mse': ('historical_mean_centered_mse', 'ml_joint_centered_mse', 'ml_mse_improvement'),
        'ml_minus_historical_rank_ic': ('ml_joint_rank_ic', 'historical_mean_rank_ic', 'ml_rank_ic_improvement'),
    }
    results = {}
    for name, (left, right, paired) in fields.items():
        differences = [Decimal(row[paired]) for row in rows]
        assert all(value.is_finite() for value in differences)
        assert all(abs(value - (Decimal(row[left]) - Decimal(row[right]))) < Decimal('1e-15')
                   for row, value in zip(rows, differences))
        point = sum(differences) / len(rows)
        summary_key = 'ml_minus_history_rank_ic' if name.endswith('rank_ic') else name
        assert abs(point - Decimal(str(summary[summary_key]))) < Decimal('1e-15')
        results[name] = {
            'equal_month_mean': str(point),
            'months_favoring_ml': sum(value > 0 for value in differences),
            'primary': exact_interval(differences, 6),
            'sensitivity': exact_interval(differences, 3),
        }
    return {
        'analysis': 'descriptive_paired_circular_block_bootstrap_after_original_evaluation',
        'analysis_date': '2026-11-29',
        'input_protocol_id': protocol['id'],
        'signal_dates': [d.isoformat() for d in dates],
        'months': len(rows),
        'common_signal_security_outcomes': 2543,
        'weighting': 'equal weight for each monthly paired difference, not each outcome',
        'quantile_method': 'linear interpolation at (n-1)*p in sorted full distribution',
        'resampling': 'ordered independent circular block starting positions with replacement',
        'results': results,
        'scope': 'exploratory 2020 development period, complete-history common subset; no refit, portfolio execution or independent reserved period',
        's05_main_gate_passed': contract['main_gate_passed'],
        'not_s05_gate_test': True,
        'code_sha256': {p.relative_to(ROOT).as_posix(): digest(p) for p in
                        (Path(__file__).resolve(), ROOT / 'tools/repro/m04_forecast_uncertainty.py')},
        'inputs_sha256': {p.relative_to(ROOT).as_posix(): digest(p) for p in
                          (metrics_path, protocol_path, summary_path, s05_protocol_path, contract_path)},
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true', help='compare with the saved report')
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    output = json.dumps(run(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        if args.output.read_text(encoding='utf-8') != output:
            raise SystemExit('report differs')
        print(f'OK: {args.output}')
    else:
        args.output.write_text(output, encoding='utf-8')
        print(f'Wrote {args.output}')


if __name__ == '__main__':
    main()
