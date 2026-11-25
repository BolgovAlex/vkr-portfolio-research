"""Проверка переноса замороженных правил и сравнение с пассивной долей SPY."""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

import numpy as np

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 'goal_shortfall'
if not (SOURCE / 'experiment.py').is_file():
    SOURCE = HERE.parent / 'shortfall'
sys.path.insert(0, str(SOURCE))
from experiment import ALTERNATIVE, BASE, Game, MODEL, PROTOCOL as TRAINING, digest, mean_and_mc_interval, scenarios, solve

PROTOCOL = HERE / 'protocol.json'


def monthly_input(path, study):
    with path.open(newline='') as stream:
        rows = list(csv.DictReader(stream))
    labels = [f'{year}-{month:02d}' for year in range(2016, 2022) for month in range(1, 13)]
    if [row['month'] for row in rows] != labels or (labels[0], labels[-1]) != (
        study['block_source']['first_month'], study['block_source']['last_month']
    ):
        raise ValueError('Ожидаются 72 последовательных месяца 2016–2021')
    values = np.array([[float(row['real_total_return']), float(row['nominal_price_return'])] for row in rows])
    if not np.isfinite(values).all() or not (values > -1.).all():
        raise ValueError('Некорректная месячная доходность')
    return values


def macro_scenarios(law, game, monthly, months, count, seed):
    rng = np.random.default_rng(np.random.SeedSequence([seed, 7001]))
    first = rng.integers(months, size=count)
    second = rng.integers(months - 1, size=count)
    second += second >= first
    mask = (np.arange(months)[:, None] == first) | (np.arange(months)[:, None] == second)
    if law == 'original_markov':
        source = scenarios(game, months, count, seed)
        return [(r, s / game.collateral, mask[t]) for t, (r, s, _) in enumerate(source)]
    block = int(law.rsplit('_', 1)[-1])
    assert months % block == 0
    market = np.random.default_rng(np.random.SeedSequence([seed, block]))
    origins = market.integers(len(monthly) - block + 1, size=(months // block, count))
    indices = (origins[:, None, :] + np.arange(block)[None, :, None]).reshape(months, count)
    sample = monthly[indices]
    regimes = np.zeros((months, count), dtype=np.int8)
    regimes[1:] = sample[:-1, :, 1] <= -.05
    return [(regimes[t], sample[t, :, 0], mask[t]) for t in range(months)]


def freeze_original(game, study, *, policy_names=None):
    training = json.loads(TRAINING.read_text())
    reference = json.loads((SOURCE / 'synthetic_60.json').read_text())
    assert study['months'] == reference['months'] and study['goal_real_usd'] == training['goal_real_usd']
    assert training['miss_budget'] == study['miss_budget']
    assert reference['study_sha256'] == digest(TRAINING)
    assert reference['scenario_law_sha256'] == digest(MODEL / 'protocol.json')
    assert reference['solver_sha256'] == digest(MODEL / 'goal_game.py')
    tables = {}
    names = training['goal_weights'] if policy_names is None else policy_names
    for name in names:
        weight = training['goal_weights'][name]
        score, actions = solve(
            game, study['months'], study['goal_real_usd'], study['miss_budget'], training['decision_information'],
            save_policy=True, all_budget_actions=True, deposit_at_end=True, goal_weight=weight,
            grid_initial_wealth=training['maximum_opening_wealth_grid_real_usd'] // game.quantum,
        )
        assert abs(score[study['miss_budget']] - reference['robust_components'][name]['worst_weighted_score']) < 1e-13
        tables[name] = actions
    return tables


def ledger(game, study, rows, blocked_execution, *, policy=None, passive_fraction=None,
           calendar_units=None, wealth_reference=None, capture_profile=False):
    assert sum(rule is not None for rule in (policy, passive_fraction, calendar_units)) == 1
    n = len(rows[0][0])
    target, cap = study['goal_real_usd'], study['max_target_stock_usd']
    contribution, fee = study['monthly_real_contribution_usd'], study['fee_per_side']
    if wealth_reference is not None:
        assert policy is not None and len(wealth_reference) == len(rows) and min(wealth_reference) >= cap
    if calendar_units is not None:
        assert len(calendar_units) == len(rows) and all(0 <= q < game.levels for q in calendar_units)
    cash = np.full(n, study['initial_real_usd'], dtype=float)
    stock, exposure, drawdown, fees = (np.zeros(n) for _ in range(4))
    unit_index, peak = np.ones(n), np.ones(n)
    turnover = np.zeros(n) if capture_profile else None
    monthly_exposure, pretrade_median = [], []
    clipped = np.zeros(n, dtype=int)
    budget = np.full(n, study['miss_budget'])
    earmark = cash * passive_fraction if passive_fraction is not None else None
    unit_notional = game.collateral * game.quantum
    for t, (regime, real_return, blocked) in enumerate(rows):
        before = cash + stock
        if capture_profile and policy is not None:
            pretrade_median.append(float(np.median(before)))
        if passive_fraction is not None:
            requested = np.minimum(np.maximum(cap - stock, 0.), earmark / (1. + fee))
        else:
            held = np.floor(stock / unit_notional + .5).astype(int)
            held = np.minimum(held, game.levels - 1)
            held = np.minimum(held, np.floor(before / unit_notional).astype(int))
            if policy is None:
                desired = calendar_units[t]
            else:
                decision_wealth = before if wealth_reference is None else wealth_reference[t]
                point = np.floor(decision_wealth / game.quantum).astype(int)
                clipped += point >= policy[t].shape[-1]
                point = np.minimum(point, policy[t].shape[-1] - 1)
                desired = policy[t][regime, budget, held, point].astype(int)
            requested = np.where(desired == held, 0., desired * unit_notional - stock)
        order = np.minimum(requested, cash / (1. + fee))
        order = np.where(np.abs(order) > 1e-8, order, 0.)
        denied = (order != 0.) & (budget > 0) & (blocked if blocked_execution else False)
        filled = np.where(denied, 0., order)
        budget -= denied
        cost = np.abs(filled) * fee
        fees += cost
        cash -= filled + cost
        stock += filled
        if earmark is not None:
            earmark += contribution * passive_fraction - filled - cost
            assert (earmark >= -1e-7).all()
        assert (stock >= -1e-7).all() and (cash >= -1e-7).all()
        stock_fraction = stock / (stock + cash)
        exposure += stock_fraction
        if capture_profile:
            monthly_exposure.append(float(stock_fraction.mean()))
            turnover += np.abs(filled) / before
        stock *= 1. + real_return
        unit_index *= (stock + cash) / before
        np.maximum(peak, unit_index, out=peak)
        np.maximum(drawdown, 1. - unit_index / peak, out=drawdown)
        cash += contribution
    terminal = cash + stock
    exit_value = terminal - stock * fee
    result = {
        'terminal': terminal, 'exit': exit_value, 'shortfall': np.maximum(target - terminal, 0.),
        'reached': terminal >= target, 'exposure': exposure / len(rows), 'drawdown': drawdown,
        'fees': fees, 'misses': study['miss_budget'] - budget, 'clipped': clipped,
    }
    if capture_profile:
        result.update(monthly_exposure=np.array(monthly_exposure), pretrade_median_wealth=pretrade_median,
                      annual_turnover=12 / len(rows) * turnover)
    return result


def summary(trace, study):
    return {
        'mean_real_terminal_usd': float(trace['terminal'].mean()),
        'goal_probability': float(trace['reached'].mean()),
        'mean_shortfall_usd': float(trace['shortfall'].mean()),
        'conditional_exit_goal_probability': float((trace['exit'] >= study['goal_real_usd']).mean()),
        'mean_exposure_pct': float(100 * trace['exposure'].mean()),
        'drawdown_p95_pct': float(100 * np.quantile(trace['drawdown'], study['drawdown_quantile'], method='inverted_cdf')),
        'mean_fees_usd': float(trace['fees'].mean()),
        'mean_effective_misses': float(trace['misses'].mean()),
        'wealth_grid_clips': int(trace['clipped'].sum()),
    }


def contrast(challenger, reference, study):
    a, b = (summary(r, study) for r in (challenger, reference))
    gap = a['mean_exposure_pct'] - b['mean_exposure_pct']
    return {
        'mean_exposure_gap_pp': gap,
        'passes_comparability_gate': abs(gap) <= study['max_stock_exposure_gap_percentage_points']
        and max(a['drawdown_p95_pct'], b['drawdown_p95_pct']) <= study['max_drawdown_percent'],
        'mean_shortfall_delta_usd': mean_and_mc_interval(challenger['shortfall'] - reference['shortfall']),
        'goal_probability_delta_pp': mean_and_mc_interval(
            100. * (challenger['reached'].astype(float) - reference['reached'])),
    }


def evaluate_law(law, game, monthly, tables, study):
    months = study['months']
    cal = macro_scenarios(law, game, monthly, months, study['calibration_paths'], study['calibration_seed'])
    test = macro_scenarios(law, game, monthly, months, study['evaluation_paths'], study['evaluation_seed'])
    spec = study['passive_funding_grid_basis_points']
    grid = np.arange(spec['from'], spec['to'] + 1, spec['step']) / 10000.
    results = {}
    for name in study['execution_scenarios']:
        blocked = name == 'two_uniformly_blocked_months'
        if not blocked and name != 'full_execution':
            raise ValueError(f'Неизвестный режим исполнения {name}')
        cal_passive = np.array([ledger(game, study, cal, blocked, passive_fraction=p)['exposure'].mean() for p in grid])
        dynamic, passive, dy_traces = {}, {}, {}
        for key, policy in tables.items():
            target = ledger(game, study, cal, blocked, policy=policy)['exposure'].mean()
            closest = int(np.argmin(np.abs(cal_passive - target)))
            fraction = float(grid[closest])
            active = ledger(game, study, test, blocked, policy=policy)
            comparison = ledger(game, study, test, blocked, passive_fraction=fraction)
            dy_traces[key] = active
            dynamic[key] = summary(active, study)
            passive[key] = {
                'calibration_dynamic_mean_exposure_pct': float(100 * target),
                'calibration_passive_mean_exposure_pct': float(100 * cal_passive[closest]),
                'funding_fraction': fraction,
                'evaluation': summary(comparison, study),
                'dynamic_minus_passive': contrast(active, comparison, study),
            }
        results[name] = {
            'dynamic': dynamic,
            'combined_minus_probability': contrast(dy_traces[ALTERNATIVE], dy_traces[BASE], study),
            'matched_passive_by_policy': passive,
        }
    return results


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--monthly', type=Path, default=HERE / 'monthly_inputs.csv')
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    study = json.loads(PROTOCOL.read_text())
    game = Game.from_plan(json.loads((MODEL / 'protocol.json').read_text()))
    assert (game.initial * game.quantum, game.deposit * game.quantum) == (
        study['initial_real_usd'], study['monthly_real_contribution_usd'])
    assert (game.levels - 1) * game.collateral * game.quantum == study['max_target_stock_usd']
    assert game.fee / game.collateral == study['fee_per_side']
    monthly = monthly_input(args.monthly, study)
    tables = freeze_original(game, study)
    report = {
        'protocol_sha256': digest(PROTOCOL),
        'monthly_data_sha256': digest(args.monthly),
        'frozen_policy_report_sha256': digest(SOURCE / 'synthetic_60.json'),
        'donor_month_count': len(monthly),
        'donor_summary': {
            'real_total_return_min_pct': float(100 * monthly[:, 0].min()),
            'real_total_return_max_pct': float(100 * monthly[:, 0].max()),
            'real_total_return_mean_pct': float(100 * monthly[:, 0].mean()),
            'nominal_price_stress_months': int((monthly[:, 1] <= -.05).sum()),
        },
        'return_laws': {name: evaluate_law(name, game, monthly, tables, study) for name in study['return_laws']},
    }
    serialized = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    outfile = HERE / 'evidence.json'
    if args.check:
        assert serialized == outfile.read_text()
    else:
        outfile.write_text(serialized)


if __name__ == '__main__':
    main()
