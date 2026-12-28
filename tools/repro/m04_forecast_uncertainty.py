"""Enumerate the paired six-month circular bootstrap for archived M04 scores."""

import argparse
import csv
from decimal import Decimal
from hashlib import sha256
from itertools import product
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
M04 = ROOT / 'research/completion/m04_forecast_pair'
S05_PROTOCOL = ROOT / 'research/stages/s05/final/protocol.json'
BLOCK_SIZE = 6


def quantile(values, probability):
    index = probability * (len(values) - 1)
    lower = int(index)
    fraction = index - lower
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + fraction * (values[upper] - values[lower])


def run():
    metrics_path = M04 / 'forecast_metrics.csv'
    evaluation_path = M04 / 'forecast_evaluation.json'
    evaluation = json.loads(evaluation_path.read_bytes())
    metrics_sha = sha256(metrics_path.read_bytes()).hexdigest()
    assert metrics_sha == evaluation['metrics_csv_sha256']
    assert evaluation['reserved_outcomes_read'] is False
    with metrics_path.open(newline='', encoding='utf-8') as stream:
        rows = list(csv.DictReader(stream))
    dates = [row['signal_date'] for row in rows]
    assert dates == sorted(set(dates)) and len(rows) == evaluation['months'] == 2 * BLOCK_SIZE
    assert sum(int(row['common_observed_labels']) for row in rows) == evaluation['common_observed_labels']
    assert sum(int(row['forecast_rows']) for row in rows) == evaluation['forecast_rows']
    contrasts = [Decimal(row['mse_improvement']) for row in rows]
    for row, contrast in zip(rows, contrasts):
        expected = Decimal(row['fixed_blend_centered_mse']) - Decimal(row['ml_joint_centered_mse'])
        assert abs(contrast - expected) < Decimal('1e-15')
    point = sum(contrasts) / len(rows)
    assert abs(point - Decimal(str(evaluation['equal_date_centered_mse_improvement']))) < Decimal('1e-15')
    blocks = [sum(contrasts[(start+offset) % len(rows)] for offset in range(BLOCK_SIZE))
              for start in range(len(rows))]
    bootstrap = sorted((first+second) / len(rows) for first, second in product(blocks, repeat=2))
    interval = [quantile(bootstrap, Decimal(level)) for level in ('0.025', '0.975')]
    return {
        'analysis': 'descriptive_paired_circular_block_bootstrap_after_original_evaluation',
        'contrast': 'fixed_blend_centered_mse_minus_ml_joint_centered_mse',
        'units': 'squared_return_fractions',
        'months': len(rows), 'date_min': dates[0], 'date_max': dates[-1],
        'common_observed_labels': evaluation['common_observed_labels'],
        'unobserved_labels': evaluation['unobserved_labels'], 'months_ml_lower_mse': sum(x > 0 for x in contrasts),
        'block_months': BLOCK_SIZE, 'resampled_blocks': 2, 'enumerated_equal_weight_resamples': len(bootstrap),
        'date_equal_weight_mean': str(point), 'percentile_interval_95': [str(x) for x in interval],
        'interval_includes_zero': interval[0] <= 0 <= interval[1],
        'no_refit': True, 'reserved_outcomes_read': False,
        'inputs_sha256': {path.relative_to(ROOT).as_posix(): sha256(path.read_bytes()).hexdigest()
                          for path in (metrics_path, evaluation_path, S05_PROTOCOL)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    output = parser.parse_args().output
    output.write_text(json.dumps(run(), indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
