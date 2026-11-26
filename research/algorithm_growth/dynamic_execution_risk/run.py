"""Границы риска на конечном графе исполнения с общими бюджетами."""

import argparse
from collections import defaultdict
from fractions import Fraction as Q
from itertools import product
import json
from pathlib import Path
from typing import NamedTuple

from scipy.optimize import linprog
from scipy.sparse import coo_matrix


class State(NamedTuple):
    loss: int
    bad_market: bool
    last_restriction: bool
    invested: bool


class Action(NamedTuple):
    branches: tuple
    costs: tuple


START = State(0, False, False, True)
NO_RESTRICTION = (False, False)
EVEN_PROBABILITY = Q(1, 2)
WITNESS_DENOMINATOR = 10**8


def market_probability(state):
    return Q(3 if state.bad_market else 1, 4)


def transition(state, restrictions, trigger, sale_cost):
    bad_probability = market_probability(state)
    branches = []
    restriction_mass = Q(0)
    for bad_market, probability in enumerate((1 - bad_probability, bad_probability)):
        restriction = restrictions[bad_market]
        sells = state.invested and state.loss >= trigger and not restriction
        invested = state.invested and not sells
        move = (2 if bad_market else -1) if invested else 0
        next_state = State(state.loss + sale_cost * sells + move, bool(bad_market), restriction, invested)
        branches.append((next_state, probability))
        restriction_mass += probability * restriction
    return Action(tuple(branches), (restriction_mass, restriction_mass * state.last_restriction))


def graph(months, trigger, sale_cost, preview):
    patterns = tuple(product((False, True), repeat=2)) if preview else (NO_RESTRICTION, (True, True))
    current = {START}
    layers = []
    for _ in range(months):
        layer = {
            state: tuple(transition(state, pattern, trigger, sale_cost) for pattern in patterns)
            for state in sorted(current)
        }
        layers.append(layer)
        current = {next_state for actions in layer.values() for action in actions for next_state, _ in action.branches}
    return layers, current


def solve_lp(layers, threshold, budgets):
    nodes = {(t, state): i for i, (t, state) in enumerate((t, s) for t, layer in enumerate(layers) for s in layer)}
    costs = [[] for _ in budgets]
    objective = []
    row, column, values = [], [], []
    for t, layer in enumerate(layers):
        for state, actions in layer.items():
            for action in actions:
                j = len(objective)
                row.append(nodes[t, state])
                column.append(j)
                values.append(1)
                terminal_excess = 0.0
                for successor, probability in action.branches:
                    if t + 1 < len(layers):
                        row.append(nodes[t + 1, successor])
                        column.append(j)
                        values.append(-float(probability))
                    elif successor.loss > threshold:
                        terminal_excess += float(probability)
                objective.append(-terminal_excess)
                for measure, cost in zip(costs, action.costs):
                    measure.append(float(cost))
    conservation = coo_matrix((values, (row, column)), shape=(len(nodes), len(objective))).tocsc()
    root_mass = [1] + [0] * (len(nodes) - 1)
    result = linprog(objective, A_eq=conservation, b_eq=root_mass, A_ub=costs,
                     b_ub=list(map(float, budgets)), method="highs")
    if not result.success:
        raise RuntimeError(result.message)
    return result


def exact_weights(choices):
    positive = [max(0, float(choice)) for choice in choices]
    total = sum(positive)
    if not total:
        return (Q(1),) + (Q(0),) * (len(positive) - 1)
    shares = [int(WITNESS_DENOMINATOR * choice / total) for choice in positive]
    largest = max(range(len(positive)), key=positive.__getitem__)
    shares[largest] += WITNESS_DENOMINATOR - sum(shares)
    return tuple(Q(share, WITNESS_DENOMINATOR) for share in shares)


def replay(layers, choose, threshold):
    masses = {START: Q(1)}
    costs = [Q(0), Q(0)]
    for t, layer in enumerate(layers):
        updated = defaultdict(Q)
        for state, mass in masses.items():
            for action, weight in zip(layer[state], choose(t, state)):
                joint = mass * weight
                if joint:
                    for i, cost in enumerate(action.costs):
                        costs[i] += joint * cost
                    for successor, probability in action.branches:
                        updated[successor] += joint * probability
        masses = updated
    if sum(masses.values()) != 1:
        raise ValueError("Масса исходов не равна единице")
    return sum((mass for state, mass in masses.items() if state.loss > threshold), Q(0)), tuple(costs)


def bound_with_dual(layers, terminal, threshold, budgets, multipliers):
    values = {state: Q(state.loss > threshold) for state in terminal}
    for layer in reversed(layers):
        values = {
            state: max(
                sum(probability * values[successor] for successor, probability in action.branches)
                - sum(cost * price for cost, price in zip(action.costs, multipliers))
                for action in actions
            )
            for state, actions in layer.items()
        }
    return values[START] + sum(budget * price for budget, price in zip(budgets, multipliers))


def bounds(layers, terminal, threshold, budgets, risk_no_restriction):
    result = solve_lp(layers, threshold, budgets)
    multipliers = tuple(Q(str(max(0.0, -float(value)))) for value in result.ineqlin.marginals)
    upper = min(Q(1), bound_with_dual(layers, terminal, threshold, budgets, multipliers))
    cursor = 0
    witness = {}
    for t, layer in enumerate(layers):
        for state, actions in layer.items():
            witness[t, state] = exact_weights(result.x[cursor:cursor + len(actions)])
            cursor += len(actions)
    risk, costs = replay(layers, lambda t, state: witness[t, state], threshold)
    # Примесь сценария без ограничений восстанавливает точную допустимость
    mixture = min((budget / cost for budget, cost in zip(budgets, costs) if cost > budget), default=Q(1))
    lower = mixture * risk + (1 - mixture) * risk_no_restriction
    spent = tuple(mixture * cost for cost in costs)
    if not 0 <= lower <= upper <= 1 or any(cost > limit for cost, limit in zip(spent, budgets)):
        raise ArithmeticError("Получена недопустимая оценка")
    if upper - lower > Q(1, 10**6):
        raise ArithmeticError(f"Слишком большой разрыв: {float(upper - lower)}")
    return {
        "nodes": sum(map(len, layers)),
        "variables": cursor,
        "lower": str(lower), "upper": str(upper),
        "display_lower": round(float(lower), 12), "display_upper": round(float(upper), 12),
        "gap": float(upper - lower), "budgets_used": list(map(str, spent)),
        "dual_multipliers": list(map(str, multipliers)),
    }


def experiment():
    months, trigger, sale_cost, threshold = 12, 4, 1, 10
    timed_layers, timed_terminal = graph(months, trigger, sale_cost, preview=False)
    preview_layers, preview_terminal = graph(months, trigger, sale_cost, preview=True)
    no_risk, no_cost = replay(timed_layers, lambda *_: (Q(1), Q(0)), threshold)
    if no_cost != (0, 0):
        raise AssertionError("Нулевая ветка расходует бюджет")
    cases = []
    for budget in map(Q, ("0", "1/2", "1", "2", "3", "4")):
        rate = budget / months
        independent, independent_cost = replay(timed_layers, lambda *_: (1 - rate, rate), threshold)
        cases.append({
            "max_expected_restricted_months": str(budget),
            "independent": str(independent),
            "independent_expected_adjacent_pairs": str(independent_cost[1]),
            "bounds": {
                "timed": bounds(timed_layers, timed_terminal, threshold, (budget,), no_risk),
                "next_shock_known": bounds(preview_layers, preview_terminal, threshold, (budget,), no_risk),
                "timed_adjacent_cap_1_2": bounds(timed_layers, timed_terminal, threshold, (budget, EVEN_PROBABILITY), no_risk),
                "next_shock_known_adjacent_cap_1_2": bounds(preview_layers, preview_terminal, threshold, (budget, EVEN_PROBABILITY), no_risk),
            },
        })
    return {"months": months, "start_nav_points": 100, "loss_trigger": trigger, "sale_cost": sale_cost,
            "terminal_loss_limit": threshold, "bad_given_good": "1/4", "bad_given_bad": "3/4", "cases": cases}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="сверить результат с сохраненными интервалами")
    args = parser.parse_args()
    output = experiment()
    if args.check:
        saved = json.loads(Path(__file__).with_name("evidence.json").read_text())
        for current, expected in zip(output.pop("cases"), saved.pop("cases"), strict=True):
            receipts, old_receipts = current.pop("bounds"), expected.pop("bounds")
            if receipts.keys() != old_receipts.keys():
                raise SystemExit("Изменены классы информации или бюджеты")
            for name, receipt in receipts.items():
                old = old_receipts[name]
                old_lower, old_upper = Q(old["lower"]), Q(old["upper"])
                if not 0 <= old_lower <= old_upper <= 1 or old_upper - old_lower > Q(1, 10**6):
                    raise SystemExit(f"Недопустимый сохраненный интервал: {name}")
                if (old["display_lower"], old["display_upper"], old["gap"]) != (
                    round(float(old_lower), 12), round(float(old_upper), 12), float(old_upper - old_lower)
                ):
                    raise SystemExit(f"Сводка расходится с сохраненным интервалом: {name}")
                gap = max(Q(receipt["lower"]) - old_upper, old_lower - Q(receipt["upper"]))
                if gap > Q(1, 10**8):
                    raise SystemExit(f"Границы не совпали: {name}")
            if current != expected:
                raise SystemExit("Изменен сценарий или результат независимой модели")
        if output != saved:
            raise SystemExit("Изменена постановка эксперимента")
        print("Сценарии и интервалы совпали")
    else:
        print(json.dumps(output, indent=2, ensure_ascii=False))
