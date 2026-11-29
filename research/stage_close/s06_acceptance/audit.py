"""Check the S06 replay examples against frozen prices and the S07 input receipt."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tools import s06_paths, s06_scenarios
from tools.stage_close.s03 import EXACT, MAX_REPORT_AGE, ROOT, load_json

HERE = Path(__file__).resolve().parent
RESULT = HERE / 'result.json'
JOINT = s06_scenarios.OUT / 'example_joint_scenarios.npz'
PATHS = s06_paths.OUT / 'example_paths.npz'
TOLERANCE = 3e-12


def sha256(path):
    with path.open('rb') as data:
        return hashlib.file_digest(data, 'sha256').hexdigest()


def independent_blocks(history, horizon, half_life, shrinkage):
    gross = history[horizon:] / history[:-horizon]
    raw_mean = gross.mean(axis=0)
    target_gross = raw_mean + shrinkage * (raw_mean.mean() - raw_mean)
    n = len(gross)
    decay = 2.0 ** (-1.0 / half_life)
    weighted = decay ** np.arange(n - 1, -1, -1)
    for weights in (np.full(n, 1 / n), weighted / weighted.sum()):
        factors = gross * target_gross / np.average(gross, axis=0, weights=weights)
        yield factors - 1, weights, target_gross - 1


def check_joint(example, history, protocol):
    outputs = {}
    models = independent_blocks(history, protocol['horizon_sessions'],
                                protocol['recency_half_life_sessions'], protocol['common_mean_shrinkage'])
    for label, (returns, weights, target) in zip(protocol['alternatives'], models, strict=True):
        actual = example[f'{label}_returns']
        probabilities = example[f'{label}_weights']
        covariance = example[f'{label}_covariance']
        np.testing.assert_allclose(actual, returns, rtol=0, atol=TOLERANCE)
        np.testing.assert_allclose(probabilities, weights, rtol=0, atol=1e-15)
        assert np.isfinite(probabilities).all() and (probabilities > 0).all()
        np.testing.assert_allclose(probabilities.sum(), 1, rtol=0, atol=1e-14)
        assert (actual > -1).all()
        np.testing.assert_allclose(probabilities @ actual, target, rtol=0, atol=TOLERANCE)
        deviations = (actual - target) * np.sqrt(probabilities[:, None])
        np.testing.assert_allclose(covariance, deviations.T @ deviations, rtol=0, atol=TOLERANCE)
        np.testing.assert_allclose(covariance, covariance.T, rtol=0, atol=1e-12)
        assert np.linalg.eigvalsh(covariance).min() >= -1e-10
        falling = np.count_nonzero(actual <= -0.05, axis=1)
        outcomes = falling * 4 >= actual.shape[1]
        np.testing.assert_array_equal(s06_scenarios.severe_joint_decline(actual), outcomes)
        outputs[label] = {'joint_decline_blocks': int(outcomes.sum()),
                          'joint_decline_probability': round(float(probabilities[outcomes].sum()), 12)}
    return outputs


def check_boundary_inputs(horizon, half_life, shrinkage):
    history = np.full((horizon + 2, 2), 100.0)
    for bad in (np.nan, 0, np.inf):
        invalid = history.copy()
        invalid[1, 1] = bad
        try:
            s06_scenarios.joint_blocks(invalid, horizon, half_life, shrinkage)
        except AssertionError:
            continue
        raise AssertionError(f'Unusable past price was accepted: {bad}')
    history[horizon] = (1000, 200)
    expected = independent_blocks(history, horizon, half_life, shrinkage)
    for (actual, probabilities), (returns, weights, _) in zip(
        s06_scenarios.joint_blocks(history, horizon, half_life, shrinkage), expected, strict=True
    ):
        np.testing.assert_allclose(actual, returns, rtol=0, atol=TOLERANCE)
        np.testing.assert_allclose(probabilities, weights, rtol=0, atol=1e-15)
        assert (actual[0] > actual[1]).all()
        covariance = s06_scenarios.weighted_covariance(actual, probabilities)
        assert np.isfinite(covariance).all() and np.linalg.eigvalsh(covariance).min() >= -1e-10


def check_features(history, cumulative, checkpoints, horizon, features):
    past = np.broadcast_to(history / history[-1], (len(cumulative), *history.shape))
    combined = np.concatenate((past, cumulative), axis=1)
    for checkpoint in checkpoints:
        end = len(history) + checkpoint * horizon
        segment = combined[:, end-len(history):end]
        current = segment[:, -1, :]
        daily = segment[:, 1:, :] / segment[:, :-1, :] - 1
        values = [current / segment[:, -(lag + 1), :] - 1 for lag in (21, 63, 126, 252)]
        values += [daily[:, -lag:, :].std(axis=1, ddof=1) * np.sqrt(252) for lag in (21, 63)]
        values.append(current / segment[:, -252:, :].max(axis=1) - 1)
        np.testing.assert_allclose(features[:, checkpoint], np.stack(values, axis=-1), rtol=2e-10, atol=5e-12)


def check_cfo(example, signal, securities):
    fields = ['security_id', 'signal_date', 'available_date', 'period_end', EXACT]
    receipt = load_json(s06_paths.S03_RECEIPT)
    source = s06_paths.S03_PROVENANCE.relative_to(ROOT).as_posix()
    assert sha256(s06_paths.S03_PROVENANCE) == next(item['sha256'] for item in receipt['outputs'] if item['path'] == source)
    records = pd.read_parquet(s06_paths.S03_PROVENANCE, columns=fields)
    facts = records.loc[records.signal_date.eq(signal.date().isoformat())].set_index('security_id').reindex(securities)
    observed = facts[EXACT].notna()
    assert pd.to_datetime(facts.loc[observed, 'available_date']).le(signal).all()
    age = (signal - pd.to_datetime(facts.period_end)).dt.days.to_numpy()
    assert ((age[observed] >= 0) & (age[observed] <= MAX_REPORT_AGE)).all()
    days = age + 30 * example['checkpoint'][:, None]
    expected = np.where(days <= MAX_REPORT_AGE, facts[EXACT].to_numpy(float), np.nan)
    np.testing.assert_allclose(example['carry_forward_cfo'], expected, rtol=0, atol=0, equal_nan=True)
    return int(observed.sum()), int(np.isfinite(expected[-1]).sum())


def check_paths(example, history, returns, protocol):
    horizon, count = protocol['block_sessions'], protocol['blocks_per_path']
    factors, draws = example['price_factors'], example['drawn_historical_block']
    n = len(factors)
    assert factors.shape == (16, horizon * count, history.shape[1])
    assert draws.shape == (n, count) and np.issubdtype(draws.dtype, np.integer)
    assert (draws >= 0).all() and (draws < len(returns)).all()
    assert np.isfinite(factors).all() and (factors > 0).all()
    seed = protocol['sampling_seeds'][0]
    expected_draws = np.random.default_rng(seed).integers(0, len(returns), size=(protocol['paths_per_seed'], count))
    np.testing.assert_array_equal(draws, expected_draws[:n])
    targets = 1 + returns[draws]
    np.testing.assert_allclose(factors[:, horizon - 1::horizon], np.cumprod(targets, axis=1),
                               rtol=4e-12, atol=1e-12)
    daily = (history[1:] / history[:-1])[draws[..., None] + np.arange(horizon)]
    correction = (targets / np.prod(daily, axis=2)) ** (1 / horizon)
    factors_from_prices = np.cumprod((daily * correction[:, :, None, :]).reshape(factors.shape), axis=1)
    np.testing.assert_allclose(factors, factors_from_prices, rtol=4e-12, atol=1e-12)
    checkpoints = np.arange(count + 1)
    np.testing.assert_array_equal(example['checkpoint'], checkpoints)
    assert example['rolling_price_features'].shape == (n, len(checkpoints), history.shape[1], 7)
    check_features(history, factors, checkpoints, horizon, example['rolling_price_features'])


def check_shared_s07_inputs():
    broad = ROOT / 'runs/s07/run01/broad.csv'
    receipt = load_json(broad.with_name('run.json'))
    expected = next(item['sha256'] for item in receipt['outputs'] if item['path'] == broad.relative_to(ROOT).as_posix())
    assert sha256(broad) == expected
    by_date = defaultdict(dict)
    with broad.open(newline='') as file:
        for row in csv.DictReader(file):
            paths = by_date[row['origin']]
            assert row['method'] not in paths
            paths[row['method']] = row['scenario_sha256']
    for methods in by_date.values():
        assert {'kelly', 'markowitz'} <= methods.keys()
        assert len(methods) == 4 and len(set(methods.values())) == 1
        assert len(methods['kelly']) == 64
    assert len(by_date) == 3
    return len(by_date)


def audit():
    protocol = load_json(s06_scenarios.PROTOCOL)
    paths_protocol = load_json(s06_paths.CONFIG)
    signal = pd.Timestamp(protocol['release_example'])
    assert signal == pd.Timestamp(paths_protocol['origins'][-1]) == pd.Timestamp('2020-03-31')
    calendar, roster, source, receipts = s06_scenarios.load_frozen_inputs(protocol)
    names = roster.loc[roster.signal_date.eq(signal)]
    securities = names.security_id.to_numpy(dtype=str)
    assert len(securities) == len(set(securities)) == 322 and names.security_id.is_monotonic_increasing
    sessions = calendar.loc[:signal].tail(protocol['historical_sessions'])
    assert len(sessions) == 253 and sessions.index[-1] == signal
    assert sessions.daily_bar_available_at_utc.le(calendar.at[signal, 'signal_at_utc']).all()
    history = source.loc[sessions.index, names.provider_ticker].to_numpy()
    assert np.isfinite(history).all() and (history > 0).all()
    horizon = protocol['horizon_sessions']
    check_boundary_inputs(horizon, protocol['recency_half_life_sessions'], protocol['common_mean_shrinkage'])

    with np.load(JOINT, allow_pickle=False) as joint, np.load(PATHS, allow_pickle=False) as paths:
        for example in (joint, paths):
            np.testing.assert_array_equal(example['security_id'], securities)
        np.testing.assert_array_equal(joint['scenario_end_date'], sessions.index[horizon:].strftime('%Y-%m-%d'))
        probabilities = check_joint(joint, history, protocol)
        check_paths(paths, history, joint['uniform_blocks_returns'], paths_protocol)
        cfo_start, cfo_final = check_cfo(paths, signal, securities)
        return {
            'signal': signal.date().isoformat(), 'securities': len(securities),
            'historical_sessions': len(history), 'joint_blocks': len(joint['scenario_end_date']),
            'joint_event_comparison': probabilities, 'sample_paths': len(paths['price_factors']),
            'sessions_per_path': paths['price_factors'].shape[1], 'feature_checkpoints': len(paths['checkpoint']),
            'features_per_security': paths['rolling_price_features'].shape[-1],
            'cfo_assets_at_signal_and_final_checkpoint': [cfo_start, cfo_final],
            'input_checks': ['nan_rejected', 'zero_rejected', 'infinity_rejected', 'positive_extreme_retained'],
            's07_common_scenario_hash_origins': check_shared_s07_inputs(),
            'input_sha256': {r['path']: r['sha256'] for r in receipts},
            'replay_example_sha256': {p.name: sha256(p) for p in (JOINT, PATHS)},
            'archived_examples_compared': False, 'reserved_outcomes_read': False,
        }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = audit()
    if args.check:
        if result != load_json(RESULT):
            raise SystemExit('S06 acceptance result differs')
    else:
        RESULT.write_text(json.dumps(result, indent=2) + '\n')
    print(f"S06: {result['securities']} securities, {result['joint_blocks']} joint blocks, "
          f"{result['sample_paths']} paths, {result['feature_checkpoints']} checkpoints")


if __name__ == '__main__':
    main()
