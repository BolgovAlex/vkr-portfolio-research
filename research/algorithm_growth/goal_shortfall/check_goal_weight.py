"""Точный оракул для полезности цели и раздельной переоценки политики."""

from collections import defaultdict
from fractions import Fraction as F
from functools import cache
from experiment import replay, scenarios
from goal_game import Game, Outcome, solve


def oracle(game, horizon, goal, weight, information, policy=None):
    """Группирует исходы по доступному наблюдению, до выбора ветки отказа."""
    target = goal // game.quantum

    @cache
    def values(month, regime, b, held, wealth):
        if wealth < held * game.collateral:
            return F(0), held
        if month == horizon:
            return weight * (wealth >= target) + (1 - weight) * min(F(wealth, target), F(1)), held

        candidates = range(game.levels) if policy is None else [policy(month, regime, b, held, wealth)]
        best, chosen = F(0), held
        for action in candidates:
            paid = wealth - abs(action - held) * game.fee
            if paid < action * game.collateral:
                continue
            permitted, refused = defaultdict(F), defaultdict(F)
            for i, outcome in enumerate(game.outcomes[regime]):
                cell = 0 if information == 'blind' else outcome.view if information == 'first_session' else i
                mass = F(outcome.mass, 100)
                forward = paid + action * outcome.shift + game.deposit
                permitted[cell] += mass * values(month + 1, outcome.next_regime, b, action, forward)[0]
                if b and action != held:
                    forward = wealth + held * outcome.shift + game.deposit
                    refused[cell] += mass * values(month + 1, outcome.next_regime, b - 1, held, forward)[0]
            worst = sum(min(result, refused[cell]) if b and action != held else result
                        for cell, result in permitted.items())
            if worst > best:
                best, chosen = worst, action
        return best, chosen

    return values


def evaluate_oracle(game, target, budget, weight, information, policy=None):
    f = oracle(game, 1, target, weight, information, policy)
    return f(0, game.initial_regime, budget, game.initial_exposure, game.initial)


def exact_examples():
    game = Game(1, 109, 0, 50, 0, 2, 0, 0, ((Outcome('h', 1, 0, 10), Outcome('h', -29, 0, 90)),))
    assert evaluate_oracle(game, 110, 0, F(1), 'first_session') == (F(1, 10), 1)
    assert evaluate_oracle(game, 110, 0, F(1, 2), 'first_session') == (F(109, 220), 0)
    fixed = lambda *_: 1
    assert evaluate_oracle(game, 110, 0, F(1, 2), 'first_session', fixed)[0] == F(47, 110)
    game = Game(1, 100, 0, 50, 0, 2, 0, 0, ((Outcome('h', 10, 0, 40), Outcome('h', -20, 0, 60)),))
    assert evaluate_oracle(game, 110, 1, F(1), 'first_session', fixed)[0] == 0
    assert evaluate_oracle(game, 110, 1, F(0), 'first_session', fixed)[0] == F(46, 55)
    assert evaluate_oracle(game, 110, 1, F(1, 2), 'first_session', fixed)[0] == F(5, 11)
    assert evaluate_oracle(game, 110, 1, F(0), 'full_month', fixed)[0] == F(4, 5)


def compare_solver():
    game = Game(1, 18, 2, 7, 1, 3, 0, 1, (
        (Outcome('a', -6, 1, 15), Outcome('a', 1, 1, 25), Outcome('b', -1, 0, 20), Outcome('b', 5, 0, 40)),
        (Outcome('a', 2, 0, 30), Outcome('a', -3, 1, 40), Outcome('b', 6, 0, 30)),
    ))
    goal, months, budget = 27, 3, 2
    checked = 0
    for information in ('blind', 'first_session', 'full_month'):
        for weight in (F(0), F(1, 4), F(1, 2), F(1)):
            actual, selected = solve(game, months, goal, budget, information, save_policy=True,
                                     all_budget_actions=True, deposit_at_end=True, goal_weight=float(weight))
            expected = oracle(game, months, goal, weight, information)
            def frozen(month, regime, b, held, wealth):
                return int(selected[month][regime, b, held, wealth])
            chosen = oracle(game, months, goal, weight, information, frozen)
            for b in range(budget + 1):
                start = 0, game.initial_regime, b, game.initial_exposure, game.initial
                assert abs(float(expected(*start)[0]) - actual[b]) < 1e-13
                assert expected(*start)[0] == chosen(*start)[0]
                checked += 1
            for component in (F(0), F(1)):
                reported, _ = solve(game, months, goal, budget, information, policy=selected,
                                    deposit_at_end=True, goal_weight=float(component))
                exact = oracle(game, months, goal, component, information, frozen)
                for b in range(budget + 1):
                    start = 0, game.initial_regime, b, game.initial_exposure, game.initial
                    assert abs(float(exact(*start)[0]) - reported[b]) < 1e-13
                    checked += 1
    return checked


def compare_paths():
    import numpy as np

    game = Game(1, 11, 1, 10, 0, 2, 0, 1, (
        (Outcome('a', -5, 0, 30), Outcome('b', 2, 0, 70)),
    ))
    months, count, budget, goal = 3, 61, 2, 15
    rows = scenarios(game, months, count, 441)
    assert np.sum([row[2] for row in rows], axis=0).tolist() == [2] * count
    _, learned = solve(game, months, goal, budget, 'first_session', save_policy=True,
                       all_budget_actions=True, deposit_at_end=True, goal_weight=.5)
    forced_hold = [np.ones_like(ar) for ar in learned]
    checked, defaults, effective_misses = 0, 0, 0
    for policy in (learned, forced_hold):
        for blackouts in (False, True):
            result = replay(game, policy, rows, {'goal_real_usd': goal, 'miss_budget': budget}, blackouts)
            for i in range(count):
                w, held, left = game.initial, game.initial_exposure, budget
                share = mdd = F(0)
                mark = peak = F(1)
                default = False
                for t, (regimes, shifts, unavailable) in enumerate(rows):
                    action = int(policy[t][regimes[i], left, held, w])
                    if blackouts and unavailable[i] and action != held and left:
                        action = held
                        left -= 1
                    available = w - abs(action - held) * game.fee
                    share += F(action * game.collateral, available)
                    returned = available + action * int(shifts[i])
                    new_wealth = returned + game.deposit
                    if new_wealth < action * game.collateral:
                        default, w, mdd = True, 0, F(1)
                        break
                    mark *= F(returned, w)
                    peak = max(mark, peak)
                    mdd = max(mdd, 1 - mark / peak)
                    w, held = new_wealth, action
                answers = {'shortfall': max(0, goal - w), 'reached': int(w >= goal),
                           'drawdown': mdd, 'stock_fraction': share / months,
                           'misses': budget - left, 'default': default}
                for key, value in answers.items():
                    assert abs(float(result[key][i]) - float(value)) < 1e-13, (key, i, value)
                checked += 1
                defaults += default
                effective_misses += budget - left
    assert defaults and effective_misses
    return checked, defaults, effective_misses


if __name__ == '__main__':
    exact_examples()
    print('Точные примеры прошли')
    print('Сверено целевых значений и переоценок', compare_solver())
    print('Сверено траекторий, поглощений и примененных отказов', *compare_paths())
