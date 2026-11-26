"""Проверка точной формулы через линейную задачу по совместным массам."""

from fractions import Fraction as Q
from itertools import product

from scipy.optimize import linprog

from run import Budget, Group, run_cost, sharp_bound, witness


def lp_bound(attempts, reveal_after, groups, budgets):
    leaves = tuple(product(range(len(groups)), (0, 1), range(attempts + 1)))
    objective = [-int(shock == 1 and failures == attempts) for _, shock, failures in leaves]
    equalities = []
    means = []
    for i, group in enumerate(groups):
        for shock, conditional_mass in enumerate((1 - group.shock, group.shock)):
            equalities.append([int(j == i and y == shock) for j, y, _ in leaves])
            means.append(float(group.mass * conditional_mass))
        for n in range(reveal_after):
            equalities.append([
                float(shock - group.shock) * (j == i and failures == n)
                for j, shock, failures in leaves
            ])
            means.append(0.0)
    result = linprog(objective, A_eq=equalities, b_eq=means,
                     A_ub=[[budget.cost[n] for _, _, n in leaves] for budget in budgets] or None,
                     b_ub=[float(budget.limit) for budget in budgets] or None, method="highs")
    if not result.success:
        raise ArithmeticError(result.message)
    return -result.fun


def check_witness(attempts, reveal_after, groups, budgets, bound):
    risks = []
    spends = [Q(0)] * len(budgets)
    for group, risk in zip(groups, bound.group_risk):
        leaves = witness(attempts, reveal_after, group, risk)
        assert all(mass > 0 and 0 <= n <= attempts for _, n, mass in leaves)
        assert sum(mass for _, _, mass in leaves) == group.mass
        assert sum(mass for shock, _, mass in leaves if shock) == group.mass * group.shock
        for n in range(reveal_after):
            assert sum((shock - group.shock) * mass for shock, failures, mass in leaves if failures == n) == 0
        risks.append(sum(mass for shock, n, mass in leaves if shock and n == attempts))
        for j, budget in enumerate(budgets):
            spends[j] += sum(mass * budget.cost[n] for _, n, mass in leaves)
    assert sum(risks) == bound.probability and tuple(risks) == bound.group_risk
    assert tuple(spends) == bound.spent
    assert all(spent <= budget.limit for spent, budget in zip(spends, budgets))


def main():
    populations = (
        (Group(Q(1), Q(1, 2)),),
        (Group(Q(1), Q(1, 5)),),
        (Group(Q(1, 2), Q(1, 4)), Group(Q(1, 2), Q(3, 4))),
        (Group(Q(1, 10), Q(0)), Group(Q(1, 5), Q(1)), Group(Q(1, 5), Q(3, 4)), Group(Q(1, 2), Q(1, 10))),
        (Group(Q(2, 5), Q(1, 4)), Group(Q(0), Q(1)), Group(Q(3, 5), Q(1, 4))),
    )
    count = 0
    maximum_error = 0.0
    for m in (1, 2, 3, 5, 12):
        pair = run_cost(m, 2)
        third = tuple(n * n for n in range(m + 1))
        extra_budgets = ((), (Budget(Q(0), pair),), (Budget(Q(1, 4), pair),),
                         (Budget(Q(2), pair), Budget(Q(1, 3), third)))
        for k, groups, b, extras in product(range(m + 1), populations, (Q(0), Q(1, 5), Q(1, 2), Q(2), Q(10)),
                                              extra_budgets):
            budgets = (Budget(b, run_cost(m, 1)),) + extras
            exact = sharp_bound(m, k, groups, budgets)
            check_witness(m, k, groups, budgets, exact)
            error = abs(float(exact.probability) - lp_bound(m, k, groups, budgets))
            assert error < 1e-9, (m, k, groups, b, s, error)
            count += 1
            maximum_error = max(maximum_error, error)
    print(f"Проверено случаев: {count}, максимум расхождения с LP: {maximum_error:.3g}")


if __name__ == "__main__":
    main()
