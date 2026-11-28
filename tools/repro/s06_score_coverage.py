"""Paired uncertainty and exact missing-response ranges for original S06 scores."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from tools import s06_scenarios as s06
from tools.stage_close.s03 import file_info, load_json, save_json


PROTOCOL = s06.OUT / 'score_coverage_protocol.json'
SCORES = s06.OUT / 'development_scores.csv'
METRICS = ('crps', 'joint_brier')
OBSERVED = 'observed_archive_proxy'
TOLERANCE = 1e-9


def crps_difference_range(uniform_returns, uniform_weights, recency_returns, recency_weights):
    uniform_weights = uniform_weights / uniform_weights.sum()
    recency_weights = recency_weights / recency_weights.sum()
    knots = np.unique(np.r_[uniform_returns, recency_returns])
    if not (knots > -1).all():
        raise ValueError('Joint scenario returns must be above -100 percent')

    def curve(returns, weights):
        pair_term = weights @ np.abs(returns) - s06.weighted_crps(returns, weights, 0)
        return np.abs(knots[:, None] - returns) @ weights - pair_term

    differences = curve(recency_returns, recency_weights) - curve(uniform_returns, uniform_weights)
    minimum, maximum = (int(np.argmin(differences)), int(np.argmax(differences)))
    for index in (minimum, maximum):
        reference = s06.weighted_crps(recency_returns, recency_weights, knots[index])
        reference -= s06.weighted_crps(uniform_returns, uniform_weights, knots[index])
        assert abs(reference - differences[index]) <= 2e-12
    return {'lower': float(differences[minimum]), 'upper': float(differences[maximum]),
            'lower_witness_return': float(knots[minimum]), 'upper_witness_return': float(knots[maximum])}


def brier_difference_range(uniform_probability, recency_probability):
    difference = [(recency_probability - event)**2 - (uniform_probability - event)**2 for event in (0, 1)]
    return {'lower': min(difference), 'upper': max(difference),
            'lower_witness_event': int(np.argmin(difference)), 'upper_witness_event': int(np.argmax(difference))}


def check_formula():
    simple = crps_difference_range(np.array([0.]), np.array([1.]), np.array([1.]), np.array([1.]))
    assert simple == {'lower': -1., 'upper': 1., 'lower_witness_return': 1., 'upper_witness_return': 0.}
    # An unequal-mass example checks the pair term and both out-of-support tails.
    left, right = np.array([-.2, .07, .3]), np.array([-.1, .03, .22])
    lb, rb = np.array([.2, .3, .5]), np.array([.4, .5, .1])
    truth = [s06.weighted_crps(right, rb, y)-s06.weighted_crps(left, lb, y)
             for y in np.r_[left, right, -.99, 5.]]
    witness = crps_difference_range(left, lb, right, rb)
    np.testing.assert_allclose([witness['lower'], witness['upper']], [min(truth), max(truth)], atol=2e-12)
    bounds = brier_difference_range(.2, .4)
    np.testing.assert_allclose([bounds['lower'], bounds['upper']], [-.28, .12])


def read_scores(path, config):
    raw = path.read_bytes()
    content = raw.replace(b'\r\n', b'\n')
    assert sha256(content).hexdigest() == config['scores_lf_sha256']
    by_date = {}
    for row in csv.DictReader(StringIO(content.decode('utf-8'))):
        pair = by_date.setdefault(row['signal_date'], {})
        assert row['model'] not in pair
        pair[row['model']] = row
    assert all(set(pair) == {'uniform_blocks', 'recency_blocks'} for pair in by_date.values())
    return by_date, sha256(raw).hexdigest()


def infer(rows, config):
    controls = config['observed_inference']
    count = len(rows)
    width = controls['block_dates']
    assert count % width == 0
    rng = np.random.default_rng(controls['seed'])
    starts = rng.integers(count, size=(controls['resamples'], count // width, 1))
    dates = (starts + np.arange(width)) % count
    observed = np.array([row['status'] == OBSERVED for row in rows])
    totals = observed[dates].sum(axis=(1, 2))
    keep = totals > 0
    result = {}
    for metric in METRICS:
        differences = np.array([row[metric]['lower'] if known else np.nan for row, known in zip(rows, observed)])
        draws = np.nansum(differences[dates][keep], axis=(1, 2)) / totals[keep]
        low, high = [float(np.mean([row[metric][bound] for row in rows])) for bound in ('lower', 'upper')]
        ci = np.quantile(draws, controls['tails_per_metric']).tolist()
        result[metric] = {'mean_difference_common_observed': float(np.nanmean(differences)),
                          'bonferroni_percentile_interval': ci,
                          'all_dates_missing_response_interval': [low, high],
                          'uniform_has_strict_support_under_both_checks': ci[0] > 0 and low > 0}
    return {'observed_dates': int(observed.sum()), 'nonempty_resamples': int(keep.sum()), 'metrics': result}


def run(scores_path):
    check_formula()
    config = load_json(PROTOCOL)
    observations, scores_hash = read_scores(scores_path, config)
    protocol = load_json(s06.PROTOCOL)
    calendar, roster, matrix, input_files = s06.load_frozen_inputs(protocol)
    history_size = protocol['historical_sessions']
    params = (protocol['horizon_sessions'], protocol['recency_half_life_sessions'], protocol['common_mean_shrinkage'])
    rows = []
    for signal, names in roster.groupby('signal_date', sort=True):
        day = signal.date().isoformat()
        pair = observations[day]
        base, recency = pair['uniform_blocks'], pair['recency_blocks']
        status = base['status']
        assert status == recency['status'] and base['realized_joint_decline'] == recency['realized_joint_decline']
        assert int(base['securities']) == int(recency['securities']) == len(names)
        end = calendar.index.get_loc(signal)
        begin = end - history_size + 1
        history_cutoff = calendar.iloc[begin:end + 1].daily_bar_available_at_utc
        assert begin >= 0 and history_cutoff.le(calendar.at[signal, 'signal_at_utc']).all()
        history = matrix[names.provider_ticker].iloc[begin:end + 1].to_numpy(copy=True)
        (u, wu), (r, wr) = s06.joint_blocks(history, *params)
        pu, pr = (float(w @ s06.severe_joint_decline(values)) for values, w in ((u, wu), (r, wr)))
        assert abs(pu - float(base['joint_decline_probability'])) < TOLERANCE
        assert abs(pr - float(recency['joint_decline_probability'])) < TOLERANCE
        record = {'signal_date': day, 'status': status, 'uniform_probability': pu, 'recency_probability': pr}
        if status == OBSERVED:
            assert base['realized_joint_decline'] in ('True', 'False')
            for metric in METRICS:
                gap = float(recency[metric]) - float(base[metric])
                record[metric] = {'lower': gap, 'upper': gap}
            event = int(base['realized_joint_decline'] == 'True')
            actual_brier_gap = (pr-event)**2 - (pu-event)**2
            assert abs(record['joint_brier']['lower'] - actual_brier_gap) <= TOLERANCE
        else:
            assert all(base[metric] == recency[metric] == '' for metric in METRICS)
            record['crps'] = crps_difference_range(u.mean(axis=1), wu, r.mean(axis=1), wr)
            record['joint_brier'] = brier_difference_range(pu, pr)
        rows.append(record)
    assert len(rows) == 138 and list(observations) == [row['signal_date'] for row in rows]
    return {'protocol': config['id'], 'scores_in_use_sha256': scores_hash,
            'status_counts': dict(Counter(row['status'] for row in rows)),
            'inference': infer(rows, config),
            'inputs': [*input_files, *(file_info(p) for p in (s06.PROTOCOL, Path(s06.__file__), PROTOCOL, Path(__file__)))],
            'reserved_outcomes_read': False, 'rows': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scores', type=Path, default=SCORES)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        save_json(args.output, run(args.scores))


if __name__ == '__main__':
    main()
