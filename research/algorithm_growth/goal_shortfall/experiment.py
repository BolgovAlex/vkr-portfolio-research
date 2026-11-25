"""Сопоставить вероятность достижения и недобор на общих траекториях."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
MODEL = HERE.parent / 'long_horizon_goal'
if not (MODEL / 'protocol.json').is_file():
    MODEL = HERE.parents[1] / 'vkr_long_goal_2026-11-25/model'
sys.path.insert(0, str(MODEL))
from goal_game import Game, solve

PROTOCOL = HERE / 'protocol.json'
BASE, ALTERNATIVE = 'probability', 'probability_and_shortfall'


def freeze(game, months, study, *, verify_policy=False):
    goal, budget = study['goal_real_usd'], study['miss_budget']
    options = {'deposit_at_end': True, 'grid_initial_wealth': study['maximum_opening_wealth_grid_real_usd'] // game.quantum}
    actions, robust = {}, {}
    for name, weight in study['goal_weights'].items():
        value, policy = solve(game, months, goal, budget, study['decision_information'], save_policy=True,
                              all_budget_actions=True, goal_weight=weight, **options)
        chances = value
        if weight != 1. or verify_policy:
            fixed_chances, _ = solve(game, months, goal, budget, study['decision_information'], policy=policy, **options)
            if weight == 1.:
                np.testing.assert_allclose(fixed_chances, value, atol=1e-13, rtol=0.)
            else:
                chances = fixed_chances
        coverage, _ = solve(game, months, goal, budget, study['decision_information'],
                            policy=policy, goal_weight=0., **options)
        assert value[budget] + 1e-12 >= weight * chances[budget] + (1 - weight) * coverage[budget]
        actions[name] = policy
        robust[name] = {
            'worst_goal_probability': float(chances[budget]),
            'worst_expected_shortfall_usd': float(goal * (1. - coverage[budget])),
            'worst_weighted_score': float(value[budget]),
            'starting_notional_usd': int(policy[0][game.initial_regime, budget, game.initial_exposure, game.initial])
            * game.collateral * game.quantum,
        }
    assert robust[BASE]['worst_goal_probability'] + 1e-12 >= robust[ALTERNATIVE]['worst_goal_probability']
    return actions, robust


def scenarios(game, months, n, seed):
    rng = np.random.default_rng(seed)
    uniforms = rng.integers(0, 100, size=(months, n))
    first = rng.integers(0, months, size=n)
    second = rng.integers(0, months - 1, size=n)
    second += second >= first
    regimes = np.full(n, game.initial_regime)
    rows = []
    cum = np.array([np.cumsum([o.mass for o in row]) for row in game.outcomes])
    shifts = np.array([[o.shift for o in row] for row in game.outcomes])
    next_regimes = np.array([[o.next_regime for o in row] for row in game.outcomes])
    for t in range(months):
        outcome = np.sum(uniforms[t, :, None] >= cum[regimes], axis=1)
        rows.append((regimes, shifts[regimes, outcome], (first == t) | (second == t)))
        regimes = next_regimes[regimes, outcome]
    return rows


def replay(game, policy, rows, study, use_blackouts):
    n = len(rows[0][0])
    wealth = np.full(n, game.initial)
    held = np.full(n, game.initial_exposure)
    budget = np.full(n, study['miss_budget'])
    liquid = np.ones(n, dtype=bool)
    equity_fraction = np.zeros(n)
    index = np.ones(n)
    top = np.ones(n)
    mdd = np.zeros(n)
    for t, (regime, shift, blackout) in enumerate(rows):
        assert (wealth >= 0).all() and wealth.max() < policy[t].shape[-1]
        requested = policy[t][regime, budget, held, wealth].astype(int)
        assert (wealth[liquid] >= (requested * game.collateral + np.abs(requested - held) * game.fee)[liquid]).all()
        denied = liquid & (requested != held) & (budget > 0) & (blackout if use_blackouts else False)
        budget -= denied
        executed = np.where(denied, held, requested)
        available = wealth - np.abs(executed - held) * game.fee
        equity_fraction += np.divide(executed * game.collateral, available, out=np.zeros(n), where=liquid & (available > 0))
        next_wealth = available + executed * shift + game.deposit
        liquid &= next_wealth >= executed * game.collateral
        ratio = np.divide(next_wealth - game.deposit, wealth, out=np.ones(n), where=wealth > 0)
        index *= np.where(liquid, ratio, 0.)
        np.maximum(top, index, out=top)
        np.maximum(mdd, 1. - index / top, out=mdd)
        wealth = np.where(liquid, next_wealth, 0)
        held = np.where(liquid, executed, 0)
    terminal = wealth * game.quantum
    return {
        'shortfall': np.maximum(0, study['goal_real_usd'] - terminal),
        'reached': (terminal >= study['goal_real_usd']).astype(float),
        'drawdown': mdd,
        'stock_fraction': equity_fraction / len(rows),
        'misses': study['miss_budget'] - budget,
        'default': ~liquid,
    }


def mean_and_mc_interval(delta):
    mean = delta.mean()
    margin = 1.95996398454 * delta.std(ddof=1) / np.sqrt(delta.size)
    return {'mean': float(mean), 'mc_95_interval': [float(mean - margin), float(mean + margin)]}


def compare(outcomes, active, cash, study):
    stats, means = {}, {}
    for name, result in outcomes.items():
        fraction = active[name]
        for metric, cash_value in (('shortfall', cash), ('reached', float(cash == 0))):
            means[name, metric] = fraction * result[metric] + (1. - fraction) * cash_value
        quantile = study['synthetic_drawdown_quantile']
        stock_quantile = (quantile - (1. - fraction)) / fraction if fraction else 0.
        drawdown = float(np.quantile(result['drawdown'], stock_quantile, method='inverted_cdf')) if stock_quantile > 0 else 0.
        stats[name] = {
            'mean_shortfall_usd': float(means[name, 'shortfall'].mean()),
            'reach_probability': float(means[name, 'reached'].mean()),
            'mean_stock_fraction_pct': float(100 * fraction * result['stock_fraction'].mean()),
            'drawdown_p95_pct': 100 * drawdown,
            'mean_execution_misses': float(fraction * result['misses'].mean()),
            'default_probability': float(fraction * result['default'].mean()),
            'active_policy_start_probability': fraction,
        }
    difference = stats[ALTERNATIVE]['mean_stock_fraction_pct'] - stats[BASE]['mean_stock_fraction_pct']
    return {
        'alternatives': stats,
        'exposure_gap_pp': difference,
        'passes_comparability_gate': abs(difference) <= study['exposure_gap_max_percentage_points']
        and max(s['drawdown_p95_pct'] for s in stats.values()) <= study['drawdown_max_percent'],
        'shortfall_delta_usd': mean_and_mc_interval(means[ALTERNATIVE, 'shortfall'] - means[BASE, 'shortfall']),
        'reach_delta_pp': mean_and_mc_interval(100 * (means[ALTERNATIVE, 'reached'] - means[BASE, 'reached'])),
    }


def forward(game, actions, months, study):
    calibration = scenarios(game, months, study['scenario_count_calibration'], study['calibration_seed'])
    evaluation = scenarios(game, months, study['scenario_count_evaluation'], study['evaluation_seed'])
    cash_gap = max(0, study['goal_real_usd'] - (game.initial + months * game.deposit) * game.quantum)
    results = {}
    for label in study['synthetic_execution']:
        use_blackouts = label == 'two_uniformly_blocked_months'
        shares = {name: float(replay(game, policy, calibration, study, use_blackouts)['stock_fraction'].mean())
                  for name, policy in actions.items()}
        low = min(shares.values())
        active = {name: low / share if share else 1. for name, share in shares.items()}
        outcomes = {name: replay(game, policy, evaluation, study, use_blackouts) for name, policy in actions.items()}
        results[label] = {
            'calibration_mean_stock_fraction_pct': {name: share * 100 for name, share in shares.items()},
            'same_notional_cap': compare(outcomes, {name: 1. for name in actions}, cash_gap, study),
            'matched_average_stock_exposure': compare(outcomes, active, cash_gap, study),
        }
    return results


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--months', type=int, choices=(36, 48, 60), required=True)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--with-history', action='store_true', help='Использовать локальные проверенные входы')
    args = parser.parse_args()
    if args.with_history:
        if not (HERE / 'history.py').is_file():
            parser.error('Для истории нужны локальный модуль учета и проверенные исходные данные')
        from history import run_history
    study = json.loads(PROTOCOL.read_text())
    source = MODEL / 'protocol.json'
    game = Game.from_plan(json.loads(source.read_text()))
    assert game.initial * game.quantum == study['initial_real_usd']
    assert game.deposit * game.quantum == study['deposit_real_usd']
    assert (game.levels - 1) * game.collateral * game.quantum == study['maximum_risky_notional_real_usd']
    actions, robust = freeze(game, args.months, study, verify_policy=args.check)
    synthetic = {
        'months': args.months,
        'study_sha256': digest(PROTOCOL),
        'scenario_law_sha256': digest(source),
        'solver_sha256': digest(MODEL / 'goal_game.py'),
        'robust_components': robust,
        'paired_synthetic_replays': forward(game, actions, args.months, study),
    }
    outfile = HERE / f'synthetic_{args.months}.json'
    bundles = [(outfile, synthetic)]
    if args.with_history:
        bundles.append((HERE / f'historical_{args.months}.json', run_history(game, actions, args.months, study)))
    for path, packet in bundles:
        payload = json.dumps(packet, ensure_ascii=False, indent=2, allow_nan=False, default=str) + '\n'
        if args.check:
            assert payload == path.read_text()
        else:
            path.write_text(payload)


if __name__ == '__main__':
    main()
