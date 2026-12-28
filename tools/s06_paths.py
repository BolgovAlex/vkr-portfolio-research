"""Generate and verify multi-step paths with the accepted S06 monthly scenario law."""

from time import perf_counter
from pathlib import Path

import numpy as np
import pandas as pd

from tools.s03_bridge import EXACT, PRICE_FIELDS, PRICES
from tools.s06_scenarios import PROTOCOL as ONE_STEP, joint_blocks, load_frozen_inputs
from tools.stage_close.s03 import MAX_REPORT_AGE, ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s06/paths'
CONFIG = OUT / 'protocol.json'
S03_RECEIPT = ROOT / 'research/stages/s03/bridge/verification.json'
S03_PROVENANCE = ROOT / 'research/stages/s03/bridge/provenance_development.parquet'
ADJUDICATIONS = ROOT / 'research/stages/s02/final'


def market_features(prices):
    current = prices[..., -1, :]
    momentum = [current / prices[..., -(lag + 1), :] - 1 for lag in (21, 63, 126, 252)]
    volatility = [np.std(prices[..., -lag:, :] / prices[..., -(lag+1):-1, :] - 1,
                         axis=-2, ddof=1) * np.sqrt(252) for lag in (21, 63)]
    drawdown = current / prices[..., -252:, :].max(axis=-2) - 1
    return np.stack([*momentum, *volatility, drawdown], axis=-1)


def path_factors(history, accepted, block, count, paths, seed):
    base_log = np.diff(np.log(history), axis=0)
    starts = np.random.default_rng(seed).integers(0, len(accepted), size=(paths, count))
    daily_index = starts[..., None] + np.arange(block)
    raw = base_log[daily_index]
    target_log = np.log1p(accepted[starts])
    daily_adjustment = (target_log - raw.sum(axis=-2)) / block
    log_returns = (raw + daily_adjustment[..., None, :]).reshape(paths, block * count, history.shape[1])
    trajectory = np.exp(np.cumsum(log_returns, axis=1))
    checkpoints = trajectory[:, block - 1::block, :]
    np.testing.assert_allclose(checkpoints, np.exp(np.cumsum(target_log, axis=1)), rtol=4e-12, atol=1e-12)
    np.testing.assert_allclose(checkpoints[:, 0, :] - 1, accepted[starts[:, 0]], rtol=3e-12, atol=1e-12)
    assert np.isfinite(trajectory).all() and (trajectory > 0).all()
    return trajectory, starts


def available_cfo(provenance, signal, securities, checkpoints):
    observed = provenance.loc[provenance.signal_date.eq(signal)].set_index('security_id').reindex(securities)
    signal_day = pd.Timestamp(signal)
    age = (signal_day - pd.to_datetime(observed.period_end)).dt.days.to_numpy(float)
    age_on_path = age[None, :] + checkpoints[:, None] * 30
    values = observed[EXACT].to_numpy(float)
    chosen = np.isfinite(values)
    assert observed.loc[chosen, 'available_date'].le(signal).all()
    assert np.all((age[chosen] >= 0) & (age[chosen] <= MAX_REPORT_AGE))
    carried = np.where(age_on_path <= MAX_REPORT_AGE, values[None, :], np.nan)
    assert (np.isfinite(carried).sum(axis=1)[1:] <= np.isfinite(carried).sum(axis=1)[:-1]).all()
    return carried


def update_features(history, trajectories, block, blocks):
    past = history / history[-1]
    replicated = np.broadcast_to(past[None, ...], (len(trajectories), *past.shape))
    history_plus_path = np.concatenate([replicated, trajectories], axis=1)
    features = []
    size = len(history)
    for i in range(blocks + 1):
        future = history_plus_path[:, i * block:i * block + size, :]
        features.append(market_features(future))
    result = np.stack(features, axis=1)
    assert np.isfinite(result).all()
    return result


def main():
    protocol = load_json(CONFIG)
    one_step = load_json(ONE_STEP)
    calendar, roster, source, receipts = load_frozen_inputs(one_step)
    fact_receipt = file_info(S03_PROVENANCE)
    s03 = load_json(S03_RECEIPT)
    assert s03['cutoff'] <= one_step['development_end']
    assert any(item == fact_receipt for item in s03['outputs'])
    price_receipt = file_info(PRICES)
    assert any(item == price_receipt for item in s03['inputs'])
    facts = pd.read_parquet(S03_PROVENANCE, columns=['signal_date', 'security_id', 'period_end', 'available_date', EXACT])
    identity_rules = ADJUDICATIONS / 'identity_adjudications.csv'
    action_rules = ADJUDICATIONS / 'corporate_action_adjudications.csv'
    disputed_issues = pd.read_csv(identity_rules, dtype=str)
    disputed_actions = pd.read_csv(action_rules, parse_dates=['first_regular_way_date'])
    readonly_features = pd.read_parquet(PRICES, filters=[('signal_date', '<=', pd.Timestamp(one_step['development_end']))])
    assert readonly_features.signal_date.max() <= pd.Timestamp(one_step['development_end'])
    block, blocks, paths = (protocol[key] for key in ('block_sessions', 'blocks_per_path', 'paths_per_seed'))
    assert block == int(one_step['horizon_sessions'])
    checkpoint = np.arange(blocks + 1)
    parameters = (block, one_step['recency_half_life_sessions'], one_step['common_mean_shrinkage'])
    checks, sample = [], None
    for origin in protocol['origins']:
        signal = pd.Timestamp(origin)
        names = roster.loc[roster.signal_date.eq(signal)]
        assert len(names) >= 200 and names.security_id.is_monotonic_increasing and not names.security_id.duplicated().any()
        end = calendar.index.get_loc(signal)
        begin = end + 1 - int(one_step['historical_sessions'])
        earliest = calendar.index[begin]
        assert not names.security_id.isin(disputed_issues.security_id).any()
        in_window = disputed_actions.loc[disputed_actions.first_regular_way_date.between(earliest, signal)]
        assert not names.security_id.isin(in_window.security_id).any()
        history = np.ascontiguousarray(source[names.provider_ticker].iloc[begin:end+1].to_numpy())
        assert calendar.daily_bar_available_at_utc.iloc[begin:end+1].le(calendar.at[signal, 'signal_at_utc']).all()
        uniform, _ = joint_blocks(history, *parameters)
        scenarios, _ = uniform
        cfo = available_cfo(facts, origin, names.security_id.tolist(), checkpoint)
        expected = readonly_features.loc[readonly_features.signal_date.eq(signal)].set_index('security_id').loc[names.security_id]
        results, samples = [], None
        for seed in protocol['sampling_seeds']:
            start = perf_counter()
            trajectory, draws = path_factors(history, scenarios, block, blocks, paths, seed)
            features = update_features(history, trajectory, block, blocks)
            expected_start = np.broadcast_to(expected[PRICE_FIELDS].to_numpy(), features[:, 0].shape)
            np.testing.assert_allclose(features[:, 0], expected_start, rtol=2e-10, atol=5e-12)
            # Independent compounding of the sampled whole-roster factors.
            terminal = np.prod(1 + scenarios[draws], axis=1)
            np.testing.assert_allclose(terminal, trajectory[:, -1, :], rtol=4e-12, atol=1e-12)
            assert draws.shape == (paths, blocks)
            diagnostics = np.quantile(terminal.mean(axis=1) - 1, [.05, .5, .95])
            results.append({'seed': seed, 'example_basket_terminal_return_quantiles': diagnostics.tolist()})
            if samples is None:
                indexes = draws[:16].copy()
                samples = {'security_id': names.security_id.to_numpy(dtype=str), 'drawn_historical_block': indexes,
                           'price_factors': trajectory[:16], 'rolling_price_features': features[:16],
                           'checkpoint': checkpoint, 'carry_forward_cfo': cfo}
            print(origin, seed, round(perf_counter() - start, 3), 's')
        # The active scope at this signal must be independent of later archive rows.
        all_days = source[names.provider_ticker].iloc[begin:].copy()
        all_days.loc[all_days.index > signal] = -999.
        replay = np.ascontiguousarray(all_days.loc[:signal].to_numpy())
        np.testing.assert_array_equal(replay, history)
        (past_scenarios, _), _ = joint_blocks(replay, *parameters)
        np.testing.assert_array_equal(past_scenarios, scenarios)
        replayed, draws_again = path_factors(replay, past_scenarios, block, blocks, paths, protocol['sampling_seeds'][0])
        np.testing.assert_array_equal(draws_again[:16], samples['drawn_historical_block'])
        np.testing.assert_array_equal(replayed[:16], samples['price_factors'])
        other_seed_repeated = np.array_equal(np.random.default_rng(protocol['sampling_seeds'][1]).integers(
            0, len(scenarios), size=(paths, blocks))[:16], samples['drawn_historical_block'])
        assert not other_seed_repeated
        if origin == protocol['origins'][-1]:
            sample = samples
        checks.append({'origin': origin, 'constituents': len(names), 'historical_blocks': len(scenarios),
                       'full_paths': paths * len(results), 'cfo_at_origin': int(np.isfinite(cfo[0]).sum()),
                       'cfo_at_last_checkpoint': int(np.isfinite(cfo[-1]).sum()), 'after_signal_mutation': 'passed',
                       'initial_market_features_reproduced': True, 'known_identity_and_action_conflicts': 0,
                       'separate_seed_diagnostics': results})
    assert sample is not None
    np.savez_compressed(OUT / 'example_paths.npz', **sample)
    report = {'status': 'passed_analytical_scenario_path_scope', 'simulated_sessions': block * blocks,
              'checkpoint_features': PRICE_FIELDS, 'checks': checks, 'models_fitted': 0, 'reserved_outcomes_read': False,
              'inputs': [*receipts, fact_receipt, price_receipt, file_info(CONFIG), file_info(ONE_STEP),
                         file_info(ROOT / 'tools/s06_scenarios.py'), file_info(S03_RECEIPT),
                         file_info(identity_rules), file_info(action_rules)],
              'code': file_info(Path(__file__)), 'output': file_info(OUT / 'example_paths.npz')}
    save_json(OUT / 'verification.json', report)


if __name__ == '__main__':
    main()
