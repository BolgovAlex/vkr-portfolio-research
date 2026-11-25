"""Сравнение правил накопления при одинаковом капитале, сроке и взносах."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from goal_game import Game, solve


HERE = Path(__file__).resolve().parent
PROTOCOL = HERE / 'protocol.json'


def endpoint(game, months, goal, budget, information, policy=None, *, certain=False):
    result, _ = solve(game, months, goal, budget, information, policy=policy, certain=certain)
    return float(result[-1])


def run(plan, months, goal, initial, deposit):
    game = Game.from_plan({**plan, 'initial_wealth': initial}, deposit)
    budget = plan['max_execution_delays']
    nominal, nominal_policy = solve(game, months, goal, 0, 'blind', save_policy=True)
    stressed = {name: endpoint(game, months, goal, budget, name) for name in plan['information_order']}
    cash = initial + months * deposit
    fixed = {str(level * plan['notional_per_unit']): endpoint(game, months, goal, budget, 'first_session', level)
             for level in plan['fixed_notional_units'] if level > 0}
    fixed['0'] = float(cash >= goal)
    nominal_stressed = endpoint(game, months, goal, budget, 'first_session', nominal_policy)
    epsilon = 2e-12
    ranked = [float(nominal[0]), *(stressed[x] for x in plan['information_order'])]
    assert all(0 <= x <= 1 + epsilon for x in ranked)
    assert all(right <= left + epsilon for left, right in zip(ranked[:-1], ranked[1:], strict=True))
    assert max(nominal_stressed, *fixed.values()) <= stressed['first_session'] + epsilon
    cash_monthly = max(Decimal('0'), (Decimal(goal) - initial) / months)
    return {
        'protocol_sha256': sha256(PROTOCOL.read_bytes()).hexdigest(),
        'months': months, 'initial_real_usd': initial, 'real_deposit_monthly_usd': deposit,
        'real_goal_usd': goal, 'cash_contribution_only_usd': cash,
        'growth_needed_above_contributions_usd': max(0, goal - cash),
        'cash_exposure_zero_required_monthly_usd': str(cash_monthly),
        'state': {'law': 'synthetic', 'execution_delays_allowed': budget, 'fees_bps': plan['fee_bps_per_side']},
        'chance_optimal_if_no_delays': float(nominal[0]), 'chance_nominal_plan_under_first_session_stress': nominal_stressed,
        'optimal_goal_chance_by_information': stressed, 'fixed_real_notional_chance_under_first_session_stress': fixed,
        'pilot_reliability_reference': float(plan['target_reliability']),
        'first_action_notional_without_delays_usd': (
            int(nominal_policy[0][game.initial_regime, game.initial_exposure, game.initial]) * plan['notional_per_unit']),
    }


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--months', type=int, required=True)
    cli.add_argument('--goal', type=int, required=True)
    cli.add_argument('--initial', type=int)
    cli.add_argument('--deposit', type=int)
    args = cli.parse_args()
    plan = json.loads(PROTOCOL.read_text())
    initial = args.initial if args.initial is not None else plan['initial_wealth']
    deposit = args.deposit if args.deposit is not None else plan['monthly_deposit']
    if not (36 <= args.months <= 60):
        cli.error('На первом этапе доступны сроки от 36 до 60 месяцев')
    if min(initial, args.goal) <= 0 or deposit < 0:
        cli.error('Задайте положительный капитал и цель, взнос может быть нулевым')
    if any(value % plan['money_quantum'] for value in (initial, deposit, args.goal)):
        cli.error('Задайте капитал, взнос и цель с шагом 10 реальных долларов')
    print(json.dumps(run(plan, args.months, args.goal, initial, deposit), indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == '__main__':
    main()
