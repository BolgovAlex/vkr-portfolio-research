"""Точная граница риска остановленной последовательности повторных заявок."""

import argparse
from fractions import Fraction as Q
import json
from pathlib import Path
from typing import NamedTuple


class Group(NamedTuple):
    mass: Q
    shock: Q


class Budget(NamedTuple):
    limit: Q
    cost: tuple[int, ...]


class Bound(NamedTuple):
    probability: Q
    group_risk: tuple[Q, ...]
    spent: tuple[Q, ...]


def run_cost(attempts, length):
    return tuple(max(0, failures - length + 1) for failures in range(attempts + 1))


def sharp_bound(attempts, reveal_after, groups, budgets):
    if attempts < 1 or not 0 <= reveal_after <= attempts:
        raise ValueError("Недопустимое число попыток или момент раскрытия")
    if sum(group.mass for group in groups) != 1 or any(
        group.mass < 0 or not 0 <= group.shock <= 1 for group in groups
    ):
        raise ValueError("Некорректные веса групп или вероятности шока")
    for budget in budgets:
        if (budget.limit < 0 or len(budget.cost) != attempts + 1 or budget.cost[0] != 0
                or any(left > right for left, right in zip(budget.cost, budget.cost[1:]))):
            raise ValueError("Стоимость должна начинаться с нуля и не убывать")

    remaining = [Q(budget.limit) for budget in budgets]
    allocation = [Q(0)] * len(groups)
    order = sorted(range(len(groups)), key=lambda index: groups[index].shock, reverse=True)
    for index in order:
        mass, shock = groups[index]
        capacity = mass * shock
        if not capacity:
            continue
        costs = [budget.cost[-1] + (1 / Q(shock) - 1) * budget.cost[reveal_after] for budget in budgets]
        risk = min([capacity] + [limit / cost for limit, cost in zip(remaining, costs) if cost])
        allocation[index] = risk
        remaining = [limit - risk * cost for limit, cost in zip(remaining, costs)]
    return Bound(sum(allocation, Q(0)), tuple(allocation),
                 tuple(budget.limit - limit for budget, limit in zip(budgets, remaining)))


def witness(attempts, reveal_after, group, risk):
    """Ненулевые совместные массы (шок, число отказов, масса) внутри группы."""
    bad = group.mass * group.shock
    good = group.mass - bad
    active = risk / bad if bad and reveal_after else Q(0)
    leaves = ((0, 0, good * (1 - active)), (0, reveal_after, good * active),
              (1, 0, bad - risk), (1, attempts, risk))
    return tuple(leaf for leaf in leaves if leaf[2])


def examples():
    four = (Group(Q(1), Q(1, 4)),)
    counts = Budget(Q(1), run_cost(4, 1))
    pairs = Budget(Q(1, 4), run_cost(4, 2))
    two_counts = Budget(Q(1, 2), run_cost(2, 1))
    homogeneous = (Group(Q(1), Q(1, 2)),)
    signal = (Group(Q(1, 2), Q(1, 4)), Group(Q(1, 2), Q(3, 4)))
    return {
        "four_attempts": [
            {"reveal_after": k, "count_only": str(sharp_bound(4, k, four, (counts,)).probability),
             "count_and_pairs": str(sharp_bound(4, k, four, (counts, pairs)).probability)}
            for k in range(5)
        ],
        "earlier_two_attempt_example": [str(sharp_bound(2, k, homogeneous, (two_counts,)).probability)
                                       for k in range(3)],
        "early_signal_at_k_1": {"homogeneous": str(sharp_bound(2, 1, homogeneous, (two_counts,)).probability),
                                "observed_two_groups": str(sharp_bound(2, 1, signal, (two_counts,)).probability)},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = examples()
    if args.check:
        if result != json.loads(Path(__file__).with_name("evidence.json").read_text()):
            raise SystemExit("Сохраненный расчет отличается")
        print("Примеры точно воспроизводятся")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
