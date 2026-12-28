"""Replay goal-based portfolios on independent draws of joint S06 daily blocks."""

from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from traceback import format_exc

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools import s06_scenarios
from tools.s06_scenarios import CALENDAR
from tools.s08.risk import empirical_var, expected_shortfall, quantile_bounds
from tools.s08.simulation import make_factors, origin_inputs
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUTPUT = ROOT / 'research/goal_based_portfolio/experiment01'
PROTOCOL = OUTPUT / 'protocol.json'
MATCHED = OUTPUT / 'matched_2020'
MATCHED_2019 = OUTPUT / 'historical_2019/matched'
FIELDS = ('terminal_nav', 'paid', 'paid_on_time', 'arrears', 'late_count', 'max_arrears', 'fees', 'turnover',
          'max_drawdown', 'wealth_loss', 'shortfall', 'any_late')


def draw_prices(context, horizon, block, count, seed):
    """Add the origin mark and independently check each selected block endpoint."""
    factors, draws = make_factors(context, horizon, block, count, seed)
    prices = np.ones((count, horizon + 1, factors.shape[2]))
    prices[:, 1:] = factors
    checkpoints = prices[:, ::block]
    np.testing.assert_allclose(
        checkpoints[:, 1:] / checkpoints[:, :-1],
        1 + context['realization_law'][draws],
        rtol=5e-12,
        atol=1e-12,
    )
    return prices, draws


def tail(losses, alpha, confidence):
    bounds = quantile_bounds(losses, alpha, confidence)
    return {
        'var': empirical_var(losses, alpha),
        'es': expected_shortfall(losses, alpha),
        'var_ci_low': bounds.lower,
        'var_ci_high': bounds.upper,
        'var_upper_one_sided': bounds.upper_one_sided,
    }


def result_arrays(outcome, count):
    arrays = {name: np.asarray(outcome[name], dtype=float) for name in FIELDS}
    units = np.asarray(outcome['unit_nav'], dtype=float)
    arrays['unit_terminal'] = units if units.ndim == 1 else units[:, -1]
    for name, values in arrays.items():
        if values.shape != (count,) or not np.isfinite(values).all():
            raise ValueError(f'Incomplete scenario results for {name}: {values.shape}')
    return arrays


def summarize(arrays, capital, scheduled, risk_levels, confidence, demonstration_limits):
    unpaid = arrays['arrears']
    terminal_net = arrays['terminal_nav'] - unpaid
    shortfall = arrays['shortfall']
    shortfall_count = int(np.count_nonzero(shortfall > 0))
    count = len(terminal_net)
    result = {
        'paths': count,
        'scheduled_usd': scheduled,
        'cash_benchmark_terminal_usd': capital - scheduled,
        'mean_terminal_nav_usd': float(arrays['terminal_nav'].mean()),
        'mean_terminal_net_usd': float(terminal_net.mean()),
        'mean_paid_usd': float(arrays['paid'].mean()),
        'mean_paid_on_time_usd': float(arrays['paid_on_time'].mean()),
        'on_time_fraction_usd': float(arrays['paid_on_time'].mean() / scheduled) if scheduled else None,
        'any_late_paths': int(np.count_nonzero(arrays['any_late'])),
        'probability_any_late': float(arrays['any_late'].mean()),
        'mean_late_count': float(arrays['late_count'].mean()),
        'max_arrears_usd': float(arrays['max_arrears'].max()),
        'mean_terminal_arrears_usd': float(unpaid.mean()),
        'terminal_shortfall_paths': shortfall_count,
        'probability_terminal_shortfall': shortfall_count / count,
        'expected_terminal_shortfall_usd': float(shortfall.mean()),
        'mean_shortfall_given_failure_usd': float(shortfall.sum() / shortfall_count) if shortfall_count else None,
        'mean_fees_usd': float(arrays['fees'].mean()),
        'mean_turnover': float(arrays['turnover'].mean()),
        'mean_max_drawdown': float(arrays['max_drawdown'].mean()),
        'worst_max_drawdown': float(arrays['max_drawdown'].max()),
    }
    measures = {
        'unit_loss': 1 - arrays['unit_terminal'],
        'capital_loss_before_flows_net_arrears_usd': capital - terminal_net,
        'cash_benchmark_loss_usd': capital - scheduled - terminal_net,
    }
    for alpha in risk_levels:
        level = str(round(100 * alpha))
        for label, losses in measures.items():
            result.update({f'{label}_{key}{level}': number for key, number in tail(losses, alpha, confidence).items()})
        limit = capital * demonstration_limits[level]
        result[f'diagnostic_loss_limit{level}_usd'] = limit
        result[f'diagnostic_risk_limit_supported{level}'] = (
            result[f'cash_benchmark_loss_usd_var_upper_one_sided{level}'] <= limit
        )
    return result


def paired(fixed, adaptive, resamples):
    """Adaptive minus fixed on the same realized price paths."""
    metrics = ('shortfall', 'wealth_loss', 'fees', 'turnover', 'max_drawdown', 'any_late')
    result = {}
    for name in metrics:
        difference = adaptive[name] - fixed[name]
        bootstrap_means = difference[resamples].mean(axis=1)
        lower, upper = np.quantile(bootstrap_means, [.025, .975])
        result[f'{name}_mean_difference'] = float(difference.mean())
        result[f'{name}_difference_mc_se'] = float(difference.std(ddof=1) / np.sqrt(len(difference)))
        result[f'{name}_difference_ci_low'] = float(lower)
        result[f'{name}_difference_ci_high'] = float(upper)
    result['better_shortfall_paths'] = int(np.count_nonzero(adaptive['shortfall'] < fixed['shortfall']))
    result['worse_shortfall_paths'] = int(np.count_nonzero(adaptive['shortfall'] > fixed['shortfall']))
    return result


def draw_fingerprint(draws):
    return sha256(np.ascontiguousarray(draws, dtype='<i8').tobytes()).hexdigest()


def source_windows(origins, cutoff):
    sessions = pd.read_csv(CALENDAR, usecols=['date'], dtype=str).date.tolist()
    development = [day for day in sessions if day <= cutoff]
    windows = {}
    for origin in origins:
        end = development.index(origin) + 1
        days = development[end - 253:end]
        assert len(days) == 253 and days[-1] == origin
        windows[origin] = set(days)
    return {
        origin: {
            'first_close': min(days),
            'last_close': max(days),
            'shared_close_count': {other: len(days & other_days) for other, other_days in windows.items()},
        }
        for origin, days in windows.items()
    }


def check_fixtures():
    np.testing.assert_allclose(
        list(tail(np.array([-10., 0., 10., 20.]), .6, .5).values())[:2],
        [10., 16.25],
        rtol=0.,
        atol=1e-12,
    )
    history = np.array([[100., 100.], [110., 96.], [105., 90.], [115., 93.], [118., 88.]])
    law = history[2:] / history[:-2] - 1
    context = {'history': history, 'realization_law': law}
    prices, draws = draw_prices(context, 6, 2, 20, 13)
    equal_prices, equal_draws = draw_prices(context, 6, 2, 20, 13)
    _, other_draws = draw_prices(context, 6, 2, 20, 14)
    np.testing.assert_array_equal(prices, equal_prices)
    np.testing.assert_array_equal(draws, equal_draws)
    assert not np.array_equal(draws, other_draws)
    np.testing.assert_allclose(prices[:, 1], history[draws[:, 0] + 1] / history[draws[:, 0]])
    return ['empirical_loss_tail', 'joint_daily_block', 'fixed_seed_repeat', 'independent_seed']


def simulate_origin(origin, plan, policy_config, schedules, output, context_loader):
    from tools.s09.goals_policy import allocate, replay

    context, receipts = context_loader(origin)
    targets = allocate(context['history'], policy_config)
    horizon, block = plan['horizon_sessions'], plan['block_sessions']
    capital, goal = plan['capital_usd'], plan['terminal_goal_usd']
    risk_levels, confidence = plan['risk_levels'], plan['var_confidence']
    common_rows, contrasts, validations = [], [], []
    arrays_to_save = {}
    for batch in plan['scenario_batches']:
        seed, count = batch['seed'], batch['paths']
        prices, draws = draw_prices(context, horizon, block, count, seed)
        resamples = np.random.default_rng([plan['bootstrap_seed'], seed]).integers(
            0, count, size=(plan['bootstrap_repetitions'], count), dtype=np.int32,
        )
        arrays_to_save[f'{seed}__draws'] = draws
        print(f'{origin} seed {seed} ({count} paths)', flush=True)
        for schedule, payments in schedules.items():
            payments = np.asarray(payments, dtype=float)
            scheduled = float(payments.sum())
            cash = result_arrays(
                replay(prices[:1], np.zeros(len(context['keys'])), 'fixed', payments, policy_config), 1,
            )
            np.testing.assert_allclose(cash['terminal_nav'], capital - scheduled, atol=1e-7, rtol=0.)
            np.testing.assert_allclose(cash['unit_terminal'], 1., atol=1e-12, rtol=0.)
            np.testing.assert_allclose(cash['any_late'], 0.)
            np.testing.assert_allclose(cash['wealth_loss'], 0., atol=1e-7, rtol=0.)
            for method, weights in targets.items():
                both = {}
                for reserve in ('fixed', 'adaptive'):
                    arrays = result_arrays(replay(prices, weights, reserve, payments, policy_config), count)
                    assert arrays['max_drawdown'].min() >= -1e-12
                    assert np.all(arrays['max_arrears'] >= arrays['arrears'] - 1e-7)
                    assert (arrays['paid_on_time'] <= arrays['paid'] + 1e-7).all()
                    np.testing.assert_allclose(arrays['paid'] + arrays['arrears'], scheduled, atol=1e-7, rtol=0.)
                    independently_observed_shortfall = np.maximum(0., goal + arrays['arrears'] - arrays['terminal_nav'])
                    np.testing.assert_allclose(arrays['shortfall'], independently_observed_shortfall, atol=1e-7, rtol=0.)
                    np.testing.assert_allclose(arrays['wealth_loss'], capital - arrays['paid'] - arrays['terminal_nav'],
                                               atol=1e-7, rtol=0.)
                    tag = f'{seed}__{schedule}__{method}__{reserve}'
                    for field, values in arrays.items():
                        arrays_to_save[f'{tag}__{field}'] = values
                    both[reserve] = arrays
                    common_rows.append({
                        'origin': origin, 'seed': seed, 'schedule': schedule, 'method': method, 'reserve': reserve,
                        **summarize(arrays, capital, scheduled, risk_levels, confidence, plan['risk_demo_percent']),
                    })
                if not scheduled:
                    for field in both['fixed']:
                        np.testing.assert_array_equal(both['fixed'][field], both['adaptive'][field])
                contrasts.append({
                    'origin': origin, 'seed': seed, 'schedule': schedule, 'method': method,
                    **paired(both['fixed'], both['adaptive'], resamples),
                })
        validations.append({'seed': seed, 'path_count': count, 'draws_sha256': draw_fingerprint(draws)})
    assert len({entry['draws_sha256'] for entry in validations}) == len(validations)

    archive = output / f'scenario_paths_{origin}.npz'
    np.savez_compressed(archive, **arrays_to_save)
    origin_log = {
        'origin': origin,
        'securities': list(context['keys']),
        'history_sha256': sha256(np.ascontiguousarray(context['history'], dtype='<f8').tobytes()).hexdigest(),
        'joint_historical_blocks': len(context['realization_law']),
        'target_weights': {method: weights.tolist() for method, weights in targets.items()},
        'sampling': validations,
        'terminal_paths': file_info(archive),
    }
    return common_rows, contrasts, origin_log, receipts


def save_pooled(output, plan, config, schedules):
    rows, contrasts = [], []
    seeds = [batch['seed'] for batch in plan['scenario_batches']]
    count = sum(batch['paths'] for batch in plan['scenario_batches'])
    resamples = np.random.default_rng(plan['bootstrap_seed']).integers(
        0, count, size=(plan['bootstrap_repetitions'], count), dtype=np.int32)
    for origin in plan['origins']:
        with np.load(output / f'scenario_paths_{origin}.npz') as archive:
            for profile, payments in schedules.items():
                for method in config['methods']:
                    both = {}
                    for reserve in config['reserves']:
                        arrays = {
                            field: np.concatenate([archive[f'{seed}__{profile}__{method}__{reserve}__{field}']
                                                   for seed in seeds])
                            for field in (*FIELDS, 'unit_terminal')
                        }
                        both[reserve] = arrays
                        rows.append({'origin': origin, 'schedule': profile, 'method': method, 'reserve': reserve,
                                     **summarize(arrays, plan['capital_usd'], float(payments.sum()),
                                                 plan['risk_levels'], plan['var_confidence'],
                                                 plan['risk_demo_percent'])})
                    contrasts.append({'origin': origin, 'schedule': profile, 'method': method,
                                      **paired(both['fixed'], both['adaptive'], resamples)})
    return pd.DataFrame(rows), pd.DataFrame(contrasts)


def matched_origin(origin, output):
    match_protocol = output / 'protocol.json'
    rule = load_json(match_protocol)
    receipt_path = (output / rule['source']).resolve()
    historical = load_json(receipt_path)
    chosen = historical['windows'][0]
    assert origin == rule['origin'] == chosen['origin']
    calendar, _, adjusted, inputs = s06_scenarios.load_frozen_inputs(load_json(s06_scenarios.PROTOCOL))
    basket = chosen['basket']
    history = adjusted.loc[:origin, [item['ticker'] for item in basket]].tail(253)
    assert len(history) == 253 and str(history.index[-1].date()) == origin
    assert calendar.loc[history.index, 'daily_bar_available_at_utc'].le(calendar.loc[origin, 'signal_at_utc']).all()
    values = np.ascontiguousarray(history.to_numpy(dtype=float))
    settings = load_json(PROTOCOL)
    law, _ = s06_scenarios.joint_blocks(values, settings['allocation_block'], 63, settings['mean_shrinkage'])
    return {'keys': [item['security_id'] for item in basket], 'history': values, 'realization_law': law[0]}, [
        *inputs, file_info(match_protocol), file_info(receipt_path)]


def run(config, plan, schedules, output=OUTPUT, context_loader=origin_inputs):
    output.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc).isoformat()
    setup = {
        'run_id': plan['id'],
        'protocol_id': plan['id'],
        'stage': 'development',
        'status': 'started',
        'started_at': started,
        'configuration': plan,
        'checks': check_fixtures(),
    }
    receipt = output / 'scenario_result.json'
    if receipt.is_file() and load_json(receipt)['status'] == 'failed':
        previous_attempt = 1 + len(list(output.glob('scenario_failed_*.json')))
        receipt.replace(output / f'scenario_failed_{previous_attempt:02d}.json')
    save_json(receipt, setup)
    rows, complements, origins, inputs = [], [], [], {}
    try:
        seeds = [batch['seed'] for batch in plan['scenario_batches']]
        origins_to_run = plan['origins']
        if len(seeds) != len(set(seeds)):
            raise ValueError('Evaluation seeds must differ across replications')
        if max(origins_to_run) > plan['development_end']:
            raise ValueError('Every scenario origin must be on or before the development cutoff')
        windows = source_windows(origins_to_run, plan['development_end'])
        with threadpool_limits(1):
            for origin in origins_to_run:
                entries, paired_entries, origin_log, used_inputs = simulate_origin(
                    origin, plan, config, schedules, output, context_loader,
                )
                rows.extend(entries)
                complements.extend(paired_entries)
                origins.append({**origin_log, 'source_closes': windows[origin]})
                inputs.update({item['path']: item for item in used_inputs})
        summary_path = output / 'scenario_summary.csv'
        pair_path = output / 'scenario_paired.csv'
        pd.DataFrame(rows).to_csv(summary_path, index=False, lineterminator='\n')
        pd.DataFrame(complements).to_csv(pair_path, index=False, lineterminator='\n')
        pooled, pooled_pairs = save_pooled(output, plan, config, schedules)
        pooled_path, pooled_pair_path = output / 'scenario_pooled.csv', output / 'scenario_pooled_pairs.csv'
        pooled.to_csv(pooled_path, index=False, lineterminator='\n')
        pooled_pairs.to_csv(pooled_pair_path, index=False, lineterminator='\n')
        setup.update({
            'status': 'complete',
            'scope': 'Conditional synthetic total-return paths with joint daily blocks. No reserved historical outcomes.',
            'simulation_dependency': 'Replicate seeds are independent at each origin. Origins share random block indices '
                                     'and may share historical closes. Counts are reported by origin and seed.',
            'cash_benchmark': 'No-interest cash account after all scheduled withdrawals. Principal loss is '
                              '(initial cash minus scheduled payments) minus (terminal NAV minus arrears).',
            'fit_label_cutoff': 'Every origin uses 253 closes ending at that origin and membership known then.',
            'origins': origins,
            'input_hashes': list(inputs.values()),
            'code_version_or_hash': [file_info(item) for item in (
                Path(__file__), ROOT / 'tools/s09/goals_policy.py', PROTOCOL,
                ROOT / 'tools/s08/risk.py', ROOT / 'tools/s08/simulation.py',
                ROOT / 'tools/s06_paths.py', ROOT / 'tools/s06_scenarios.py', ROOT / 'tools/s07/run.py',
                ROOT / 'research/stages/s06/scenarios/protocol.json', ROOT / 'research/stages/s07/base/protocol.json',
                ROOT / 'research/stage_close/s02/protocol.json', ROOT / 'research/stage_close/s02/build_manifest.json',
                ROOT / 'research/stages/s02/final/identity_adjudications.csv',
                ROOT / 'research/stages/s02/final/corporate_action_adjudications.csv',
            )],
            'checks': [*setup['checks'], 'every_block_endpoint', 'no_cash_benchmark_timing_gap',
                       'scheduled_equals_paid_plus_arrears', 'terminal_shortfall_recomputed', 'wealth_loss_recomputed'],
            'outputs': [*(file_info(path) for path in (summary_path, pair_path, pooled_path, pooled_pair_path)),
                        *(row['terminal_paths'] for row in origins)],
            'metrics': {'comparison_cells': len(rows), 'paired_cells': len(complements), 'failed_paths': 0},
        })
    except Exception:
        setup.update(status='failed', errors=[format_exc()])
        raise
    finally:
        setup['ended_at'] = datetime.now(timezone.utc).isoformat()
        save_json(receipt, setup)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--matched', nargs='?', const='2020', choices=('2019', '2020'),
                        help='Use the exact nominal historical basket for this year (default 2020)')
    parser.add_argument('--check', action='store_true', help='Check receipts and independently pool the saved paths')
    args = parser.parse_args()
    from tools.s09.goals_policy import payment_schedule

    config = load_json(PROTOCOL)
    plan = {
        **{name: config[name] for name in (
            'id', 'origins', 'development_end', 'scenario_batches', 'bootstrap_seed', 'bootstrap_repetitions',
            'risk_levels', 'risk_demo_percent',
        )},
        'horizon_sessions': config['sessions'],
        'block_sessions': config['allocation_block'],
        'capital_usd': config['initial_usd'],
        'terminal_goal_usd': config['target_usd'],
        'var_confidence': .95,
    }
    payments = {profile: payment_schedule(profile, config) for profile in config['profiles']}
    output = {'2019': MATCHED_2019, '2020': MATCHED}.get(args.matched, OUTPUT)
    if args.matched:
        match = load_json(output / 'protocol.json')
        plan.update(id=match['id'], origins=[match['origin']])
        assert sum(batch['paths'] for batch in plan['scenario_batches']) == match['path_count']
    if args.check:
        result = load_json(output / 'scenario_result.json')
        assert result['status'] == 'complete' and plan == result['configuration']
        for item in (*result['code_version_or_hash'], *result['input_hashes'], *result['outputs']):
            assert file_info(ROOT / item['path']) == item, item['path']
        for table, name in zip(save_pooled(output, plan, config, payments),
                               ('scenario_pooled.csv', 'scenario_pooled_pairs.csv')):
            assert (output / name).read_text(encoding='utf-8') == table.to_csv(index=False, lineterminator='\n')
        print('PASS annual risk receipts and pooled path metrics')
    else:
        loader = (lambda origin: matched_origin(origin, output)) if args.matched else origin_inputs
        run(config, plan, payments, output, loader)


if __name__ == '__main__':
    main()
