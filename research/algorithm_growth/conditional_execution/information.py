"""Точная постановка и границы вероятности превышения для масок исполнения."""

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Search:
    lower: int
    upper: int
    mask: np.ndarray
    nodes: int


def solve_cell(offset, changes, budget, tolerance):
    """Максимум числа строгих превышений в ячейке информации.

    После исчерпания бюджета верхняя граница включает незакрытые ветви.
    Допуск применяется симметрично к нижней и верхней границам.
    """
    n, m = changes.shape
    assert offset.shape == (n,) and budget >= 0 and tolerance >= 0
    mask = np.zeros(m, dtype=bool)
    if n == 0:
        return Search(0, 0, mask, 0)
    possible = offset + np.maximum(changes, 0.).sum(axis=1) > -tolerance
    if not possible.any():
        return Search(0, 0, mask, 0)

    base = offset[possible]
    gains = changes[possible]
    always_add = np.all(gains >= 0, axis=0)
    always_omit = np.all(gains <= 0, axis=0)
    fixed = always_add & ~always_omit
    mask[fixed] = True
    base = base + gains[:, fixed].sum(axis=1)
    variable = np.flatnonzero(~(always_add | always_omit))
    priority = np.abs(gains[:, variable]).sum(axis=0)
    variable = variable[np.argsort(-priority, kind='stable')]
    gains = gains[:, variable].T
    optimistic = np.vstack((np.cumsum(np.maximum(gains, 0.)[::-1], axis=0)[::-1], np.zeros(len(base))))
    size = len(variable)
    incumbent = 0
    unresolved = 0
    nodes = 0
    chosen = []
    best = []

    def visit(depth, current):
        nonlocal incumbent, best, unresolved, nodes
        upper = int(np.count_nonzero(current + optimistic[depth] > -tolerance))
        if upper <= incumbent:
            return
        feasible = int(np.count_nonzero(current > tolerance))
        if feasible > incumbent:
            incumbent, best = feasible, chosen.copy()
        if upper <= incumbent:
            return
        if depth == size or nodes >= budget:
            unresolved = max(unresolved, upper)
            return
        nodes += 1
        included = current + gains[depth]
        variants = [(False, current), (True, included)]
        variants.sort(key=lambda item: -np.count_nonzero(item[1] + optimistic[depth + 1] > -tolerance))
        for take, next_values in variants:
            if take:
                chosen.append(variable[depth])
            visit(depth + 1, next_values)
            if take:
                chosen.pop()

    visit(0, base)
    mask[best] = True
    verified = int(np.count_nonzero(offset + changes[:, mask].sum(axis=1) > tolerance))
    return Search(verified, max(verified, incumbent, unresolved), mask, nodes)


def conditional(offset, changes, cells, labels, budget, tolerance):
    assert cells.shape == offset.shape and np.isin(cells, labels).all()
    records = {}
    for label in labels:
        selected = cells == label
        records[label] = solve_cell(offset[selected], changes[selected], budget, tolerance)
    return records


def score_policy(offset, changes, cells, masks, tolerance):
    count = 0
    for label, mask in masks.items():
        selected = cells == label
        margin = offset[selected] + changes[selected][:, mask].sum(axis=1)
        count += int(np.count_nonzero(margin > tolerance))
    return count
