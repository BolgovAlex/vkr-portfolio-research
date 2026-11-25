"""Обратный расчет срока и ежемесячного взноса для заданной цели."""

from argparse import ArgumentParser
from decimal import Decimal
import json

from goal_game import Game
from run import PROTOCOL, endpoint


def minimum_deposit(plan, months, goal, probability, step):
    # Верхняя граница по денежному счету с нулевой реальной доходностью
    initial = plan['initial_wealth']
    bound = max(0, (goal - initial + months * step - 1) // (months * step))
    visited = {}

    def chance(index):
        if index not in visited:
            game = Game.from_plan(plan, index * step)
            visited[index] = endpoint(game, months, goal, plan['max_execution_delays'], 'first_session',
                                      certain=probability == 1.)
        return visited[index]

    left, right = -1, bound
    while right - left > 1:
        middle = (left + right) // 2
        if chance(middle) >= probability:
            right = middle
        else:
            left = middle
    assert chance(right) >= probability and (left < 0 or chance(left) < probability)
    return {
        'monthly_step_usd': step, 'monthly_deposit_usd': right * step, 'monthly_deposit_cash_only_usd': bound * step,
        'chance_suggested': chance(right), 'chance_previous_deposit': None if left < 0 else chance(left),
        'tested_deposits': [{'real_deposit_usd': x * step, 'chance': y} for x, y in sorted(visited.items())],
    }


def first_month(plan, starting, last, goal, probability, deposit):
    game = Game.from_plan(plan, deposit)
    tested = []
    earliest = None
    for month in range(starting, last + 1):
        chance = endpoint(game, month, goal, plan['max_execution_delays'], 'first_session', certain=probability == 1.)
        tested.append({'months': month, 'chance': chance})
        if chance >= probability:
            earliest = month
            break
    return {'search_months': [starting, last], 'real_deposit_usd': deposit, 'first_sufficient_months': earliest,
            'tested_months': tested}


if __name__ == '__main__':
    cli = ArgumentParser(description=__doc__)
    cli.add_argument('--months', type=int, default=36)
    cli.add_argument('--last-month', type=int, default=60)
    cli.add_argument('--goal', type=int, default=150000)
    cli.add_argument('--step', type=int, default=50)
    cli.add_argument('--reliability', type=Decimal, default=Decimal('.90'))
    args = cli.parse_args()
    plan = json.loads(PROTOCOL.read_text())
    if not 36 <= args.months <= args.last_month <= 60:
        cli.error('Текущий исследовательский диапазон 36–60 месяцев')
    if args.goal <= 0 or args.step <= 0 or any(x % plan['money_quantum'] for x in (args.goal, args.step)):
        cli.error('Цель и шаг взноса должны быть положительными и кратными $10')
    if not args.reliability.is_finite() or not 0 < args.reliability <= 1:
        cli.error('Вероятность должна быть больше нуля и не выше 1')
    probability = float(args.reliability)
    result = {
        'initial_real_usd': plan['initial_wealth'], 'real_goal_usd': args.goal, 'target_chance': probability,
        'minimum_deposit_at_months': args.months,
        'deposit': minimum_deposit(plan, args.months, args.goal, probability, args.step),
        'horizon': first_month(plan, args.months, args.last_month, args.goal, probability, plan['monthly_deposit']),
    }
    if probability == 1.:
        result['reported_metric'] = 'all_positive_mass_outcomes_meet_goal'
    print(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
