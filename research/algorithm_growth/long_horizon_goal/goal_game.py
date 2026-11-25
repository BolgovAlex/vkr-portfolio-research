"""Конечная задача накопления с наблюдаемым режимом и бюджетом отказов."""

from dataclasses import dataclass
from decimal import Decimal
from functools import reduce

import numpy as np


@dataclass(frozen=True)
class Outcome:
    view: str
    shift: int
    next_regime: int
    mass: int


@dataclass(frozen=True)
class Game:
    quantum: int
    initial: int
    deposit: int
    collateral: int
    fee: int
    levels: int
    initial_regime: int
    initial_exposure: int
    outcomes: tuple[tuple[Outcome, ...], ...]

    @classmethod
    def from_plan(cls, plan, monthly_deposit=None):
        quantum = plan['money_quantum']

        def exact_money(dollars):
            quotient = Decimal(str(dollars)) / quantum
            assert quotient == quotient.to_integral_value()
            return int(quotient)

        regimes = tuple(plan['regimes'])
        notional = plan['notional_per_unit']
        outcomes = tuple(
            tuple(Outcome(view, exact_money(Decimal(notional * ret) / 100), regimes.index(follow), mass)
                  for view, ret, follow, mass in plan['regimes'][regime])
            for regime in regimes
        )
        assert all(sum(out.mass for out in row) == 100 and all(out.mass > 0 for out in row) for row in outcomes)
        deposit = plan['monthly_deposit'] if monthly_deposit is None else monthly_deposit
        fee = exact_money(Decimal(notional * plan['fee_bps_per_side']) / 10_000)
        levels = 1 + plan['max_notional_units']
        assert 0 < quantum and fee >= 0 and 1 <= levels <= 255
        return cls(quantum, exact_money(plan['initial_wealth']), exact_money(deposit), exact_money(notional),
                   fee, levels, regimes.index(plan['initial_regime']), plan['initial_exposure_units'], outcomes)


def cell_id(information, outcome, index):
    if information == 'blind':
        return 0
    if information == 'first_session':
        return outcome.view
    if information == 'full_month':
        return index
    raise ValueError(f'Неизвестный класс информации: {information}')


def grouped_values(game, values, pretrade_size, information, regime, *, certain, deposit_after=0):
    """Ожидаемые продолжения, взвешенные совместной массой каждой ячейки."""
    wealth = np.arange(pretrade_size)
    quantities = np.arange(game.levels)[:, None]
    groups = {}
    for index, out in enumerate(game.outcomes[regime]):
        label = cell_id(information, out, index)
        next_wealth = wealth + quantities * out.shift + deposit_after
        assert next_wealth.max() < values.shape[-1]
        eligible = next_wealth >= quantities * game.collateral
        continuation = values[out.next_regime, :, quantities, np.maximum(0, next_wealth)]
        # При расширенной индексации массив имеет оси [уровень, капитал, бюджет]
        continuation = np.moveaxis(continuation, -1, 0) * eligible
        contribution = continuation if certain else (out.mass / 100.) * continuation
        if label in groups:
            groups[label] = (groups[label] & contribution) if certain else (groups[label] + contribution)
        else:
            groups[label] = contribution
    return tuple(groups.values())


def solve(game, months, goal_dollars, budget, information, policy=None, save_policy=False, *, certain=False,
          all_budget_actions=False, deposit_at_end=False, grid_initial_wealth=None, goal_weight=1.0):
    """Оптимизирует индикатор цели и долю ее покрытия с весами goal_weight и 1 - goal_weight."""
    if months < 1 or not 0 <= budget <= months or goal_dollars % game.quantum:
        raise ValueError('Неверный срок, бюджет отказов или денежная сетка')
    goal = goal_dollars // game.quantum
    if not 0.0 <= goal_weight <= 1.0 or (goal_weight != 1.0 and (certain or goal <= 0)):
        raise ValueError('Доля покрытия требует положительной цели и вероятностного расчета')
    assert game.deposit >= 0
    deposit_before = 0 if deposit_at_end else game.deposit
    deposit_after = game.deposit - deposit_before
    initial_grid = game.initial if grid_initial_wealth is None else grid_initial_wealth
    assert isinstance(initial_grid, int) and initial_grid >= game.initial
    growth = max(0, max(out.shift for outcomes in game.outcomes for out in outcomes)) * (game.levels - 1)
    width_increment = game.deposit + growth
    n_regimes = len(game.outcomes)
    shape = (n_regimes, budget + 1, game.levels)
    n_terminal = initial_grid + months * width_increment + 1
    terminal_wealth = np.arange(n_terminal)[None, :]
    solvent = terminal_wealth >= np.arange(game.levels)[:, None] * game.collateral
    reached = terminal_wealth >= goal
    if goal_weight == 1.0:
        terminal = reached & solvent
    else:
        coverage = np.minimum(terminal_wealth / goal, 1.)
        terminal = solvent * (goal_weight * reached + (1. - goal_weight) * coverage)
    dtype = bool if certain else float
    merge = np.logical_and if certain else np.add
    values = np.broadcast_to(terminal.astype(dtype), (*shape, n_terminal))
    schedule = [None] * months if save_policy else None
    choice_count = budget + 1 if all_budget_actions else 1
    for month in reversed(range(months)):
        n = initial_grid + month * width_increment + 1
        tab = np.zeros((*shape, n), dtype=dtype)
        choices = np.zeros((n_regimes, choice_count, game.levels, n), dtype=np.uint8) if save_policy else None
        wealth = np.arange(n)
        for regime in range(n_regimes):
            groups = grouped_values(game, values, n + deposit_before, information, regime, certain=certain,
                                    deposit_after=deposit_after)
            for held in range(game.levels):
                missed = [group[:-1, held, deposit_before:deposit_before + n] for group in groups]
                best = tab[regime, :, held, :]
                if policy is None:
                    requested = None
                    candidates = range(game.levels)
                elif isinstance(policy, int):
                    assert 0 <= policy < game.levels
                    requested = np.minimum(policy, (wealth + deposit_before + held * game.fee) // (game.collateral + game.fee))
                    # Продажа не требует резерва под покупку, а комиссия включена в итоговую стоимость
                    requested[wealth + deposit_before >= policy * game.collateral + abs(policy - held) * game.fee] = policy
                    candidates = range(policy + 1)
                else:
                    actions = policy[month]
                    requested = actions[regime, held] if actions.ndim == 3 else actions[regime, :budget + 1, held]
                    candidates = range(game.levels)

                for new in candidates:
                    begin = deposit_before - game.fee * abs(new - held)
                    feasible = (wealth >= held * game.collateral) & (wealth + begin >= new * game.collateral)
                    if requested is not None:
                        feasible = feasible & (requested == new)
                        if not feasible.any():
                            continue
                    if begin < 0:
                        direct = [group[:, new, np.maximum(0, wealth + begin)] for group in groups]
                    else:
                        direct = [group[:, new, begin:begin + n] for group in groups]
                    possible = reduce(merge, direct).copy()
                    if new != held and budget:
                        possible[1:] = reduce(merge, (np.minimum(good[1:], bad)
                                                     for good, bad in zip(direct, missed, strict=True)))
                    better = feasible & (possible > best)
                    if choices is not None:
                        choices[regime, :, held][better[:choice_count]] = new
                    np.copyto(best, possible, where=better)
                if choices is not None:
                    # При нулевой оценке допустимым действием остается удержание
                    choices[regime, :, held][best[:choice_count] == 0.] = held
        if schedule is not None:
            schedule[month] = choices if all_budget_actions else choices[:, 0]
        values = tab
    chances = values[game.initial_regime, :, game.initial_exposure, game.initial]
    return chances if certain else np.clip(chances, 0., 1.), schedule
