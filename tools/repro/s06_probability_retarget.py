"""Evaluate a causal, mean-preserving candidate for the S06 joint event."""

import argparse
from collections import Counter
import csv
from dataclasses import dataclass, replace
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.special import expit, logit
from threadpoolctl import threadpool_limits

from tools import s06_scenarios as s06
from tools.stage_close.s03 import file_info, load_json, save_json


PROTOCOL = s06.OUT / 'probability_retarget_protocol.json'
SCORES = s06.OUT / 'development_scores.csv'


@dataclass(frozen=True)
class Label:
    probability: float
    available_at: pd.Timestamp | None
    observed: bool | None


def dated_labels(calendar, horizon, archive):
    labels = {}
    for day, score in archive.items():
        signal = pd.Timestamp(day)
        i = calendar.index.get_loc(signal)
        complete_window = i + horizon < len(calendar)
        bars = calendar.daily_bar_available_at_utc.iloc[i + 1:i + 1 + horizon]
        available_at = bars.max() if complete_window and len(bars) == horizon and bars.notna().all() else None
        if score['status'] == 'observed_archive_proxy':
            if available_at is None or score['realized_joint_decline'] not in ('True', 'False'):
                raise ValueError(f'Observed label lacks a complete dated outcome: {day}')
            observed = score['realized_joint_decline'] == 'True'
        else:
            observed = None
        labels[day] = Label(float(score['joint_decline_probability']), available_at, observed)
    return labels


def prior_observations(labels, signal_at):
    return [label for label in labels.values() if label.available_at is not None
            and label.available_at < signal_at and label.observed is not None]


def fit_intercept(prior, scenario_count):
    if not prior:
        return 0.0
    probabilities = np.array([item.probability for item in prior])
    observed = np.array([item.observed for item in prior], dtype=float)
    offsets = logit((scenario_count * probabilities + 0.5) / (scenario_count + 1))

    def gradient(intercept):
        return float(np.sum(expit(offsets + intercept) - observed) + intercept)

    radius = len(prior) + 1
    return float(brentq(gradient, -radius, radius, xtol=1e-13))


def retarget(returns, weights, shift, tolerance):
    event = s06.severe_joint_decline(returns)
    prior = float(weights @ event)
    requested = float(expit(logit(prior) + shift)) if 0 < prior < 1 and event.any() and not event.all() else prior
    assert np.isfinite(weights).all() and (weights >= 0).all() and abs(weights.sum() - 1) <= tolerance
    unchanged = {'baseline_probability': prior, 'requested_probability': requested, 'used_probability': prior,
                 'step': None, 'max_stock_mean_error': 0.0, 'mass_error': abs(float(weights.sum()) - 1),
                 'max_scenario_return_shift': 0.0}
    rejected = {'event_rejections': 0, 'numerical_rejections': 0}
    if not event.any() or event.all():
        return {**unchanged, **rejected, 'status': 'constant_event'}
    if abs(requested - prior) <= tolerance:
        return {**unchanged, **rejected, 'status': 'no_requested_change'}

    target = weights @ returns
    for step in range(7):
        trial = prior + (requested - prior) / (2 ** step)
        new_weights = weights * np.where(event, trial / prior, (1 - trial) / (1 - prior))
        try:
            amended = s06.recenter_returns(returns, new_weights, target)
        except AssertionError:
            rejected['numerical_rejections'] += 1
            continue
        new_event = s06.severe_joint_decline(amended)
        if not np.array_equal(event, new_event):
            rejected['event_rejections'] += 1
            continue
        mean_error = float(np.max(np.abs(new_weights @ amended - target)))
        mass_error = abs(float(new_weights.sum()) - 1)
        used = float(new_weights @ new_event)
        errors = np.array([mean_error, mass_error, abs(used - trial)])
        if not (np.all(errors <= tolerance) and (amended > -1).all() and (new_weights >= 0).all()):
            rejected['numerical_rejections'] += 1
            continue
        return {**unchanged, **rejected, 'status': 'retargeted', 'used_probability': used,
                'step': step, 'max_stock_mean_error': mean_error, 'mass_error': mass_error,
                'max_scenario_return_shift': float(np.max(np.abs(amended - returns)))}
    return {**unchanged, **rejected, 'status': 'rejected_all_steps'}


def paired_scores(rows, seed):
    r = [row for row in rows if row['outcome'] is not None]
    if not r:
        raise ValueError('No observed scores')
    baseline = [(row['baseline_probability'] - row['outcome']) ** 2 for row in r]
    candidate = [(row['used_probability'] - row['outcome']) ** 2 for row in r]
    values = np.array([np.nan if row['outcome'] is None else
                       (row['baseline_probability'] - row['outcome']) ** 2 -
                       (row['used_probability'] - row['outcome']) ** 2 for row in rows])
    if len(values) % 6:
        raise ValueError('The frozen calendar requires complete six-signal blocks')
    rng = np.random.default_rng(seed)
    indices = (rng.integers(len(values), size=(10_000, len(values) // 6, 1)) + np.arange(6)) % len(values)
    draws = values[indices]
    counts = np.isfinite(draws).sum(axis=(1, 2))
    scores = np.nansum(draws, axis=(1, 2))[counts > 0] / counts[counts > 0]
    return {'observed_dates': len(r), 'unknown_or_censored_dates': len(rows) - len(r),
            'baseline_brier': float(np.mean(baseline)), 'candidate_brier': float(np.mean(candidate)),
            'paired_mean_improvement': float(np.nanmean(values)),
            'paired_interval_95': np.quantile(scores, [0.025, 0.975]).tolist(),
            'nonempty_bootstrap_samples': len(scores)}


def check_example(tolerance):
    returns = np.array([[-.5, -.5], [.2, .2], [.4, .4]])
    weights = np.full(3, 1/3)
    trial = retarget(returns, weights, float(logit(.4) - logit(1/3)), tolerance)
    assert trial['step'] == 0 and abs(trial['used_probability'] - .4) <= tolerance
    assert trial['max_stock_mean_error'] < tolerance
    unchanged = retarget(returns, weights, 0, tolerance)
    assert unchanged['status'] == 'no_requested_change'
    assert retarget(np.abs(returns), weights, 1, tolerance)['status'] == 'constant_event'
    original = s06.recenter_returns
    with patch.object(s06, 'recenter_returns', side_effect=[AssertionError(), original(returns,
                      weights * np.array([1.1, 0.95, 0.95]), weights @ returns)]):
        second_try = retarget(returns, weights, float(logit(.4) - logit(1/3)), tolerance)
    assert second_try['step'] == 1 and second_try['numerical_rejections'] == 1


def run():
    plan = load_json(PROTOCOL)
    tolerance = plan['retarget']['mean_sum_and_probability_tolerance']
    check_example(tolerance)
    baseline_protocol = load_json(s06.PROTOCOL)
    calendar, roster, matrix, input_files = s06.load_frozen_inputs(baseline_protocol)
    horizon = baseline_protocol['horizon_sessions']
    history_size = baseline_protocol['historical_sessions']
    params = (horizon, baseline_protocol['recency_half_life_sessions'], baseline_protocol['common_mean_shrinkage'])
    with SCORES.open(newline='', encoding='utf-8') as f:
        archive = {row['signal_date']: row for row in csv.DictReader(f) if row['model'] == 'uniform_blocks'}
    assert set(archive) == set(roster.signal_date.dt.strftime('%Y-%m-%d'))
    labels = dated_labels(calendar, horizon, archive)
    evidence = []
    for signal, names in roster.groupby('signal_date', sort=True):
        day = signal.date().isoformat()
        i = calendar.index.get_loc(signal)
        reference_time = calendar.at[signal, 'signal_at_utc']
        past_calendar = calendar.iloc[i-history_size+1:i+1]
        assert len(past_calendar) == history_size
        assert past_calendar.daily_bar_available_at_utc.le(reference_time).all()
        history = matrix[names.provider_ticker].iloc[i-history_size+1:i+1].to_numpy(copy=True)
        (returns, weights), _ = s06.joint_blocks(history, *params)
        prior = prior_observations(labels, reference_time)
        poisoned = {key: label if label.available_at is not None and label.available_at < reference_time
                    else replace(label, probability=1-label.probability, observed=not label.observed)
                    for key, label in labels.items()}
        assert prior == prior_observations(poisoned, reference_time)
        shift = fit_intercept(prior, len(returns))
        diagnostics = retarget(returns, weights, shift, tolerance)
        own_label = labels[day]
        assert abs(diagnostics['baseline_probability'] - own_label.probability) < 1e-9
        evidence.append({'signal_date': day, 'signal_at_utc': reference_time.isoformat(),
                         'label_available_at_utc': None if own_label.available_at is None else own_label.available_at.isoformat(),
                         'outcome': None if own_label.observed is None else int(own_label.observed),
                         'training_labels': len(prior), 'training_last_available_at_utc':
                             max(item.available_at for item in prior).isoformat() if prior else None,
                         'intercept': shift, **diagnostics})
    score = paired_scores(evidence, plan['evaluation']['seed'])
    return {'protocol': plan['id'], 'signal_count': len(evidence), 'prefix_checks': len(evidence), 'score': score,
            'status_counts': dict(Counter(row['status'] for row in evidence)),
            'candidate_passes_development_rule': score['paired_interval_95'][0] > 0,
            'reserved_outcomes_read': False,
            'inputs': [*input_files, *(file_info(p) for p in (s06.PROTOCOL, Path(s06.__file__), SCORES, PROTOCOL, Path(__file__)))],
            'rows': evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        save_json(args.output, run())


if __name__ == '__main__':
    main()
