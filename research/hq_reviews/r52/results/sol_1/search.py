"""Точный минимум цены сведений с лексикографическим правилом"""

from bisect import bisect_left
from dataclasses import dataclass
from itertools import accumulate


@dataclass(frozen=True)
class Attempt:
    size: int
    visited: int
    pruned: int
    found: bool


@dataclass(frozen=True)
class Minimum:
    fixed: tuple[str, ...]
    forced: tuple[str, ...]
    analytic_lower: int
    lower_claims: tuple[str, ...]
    attempts: tuple[Attempt, ...]


def best_suffix(weights):
    return tuple(tuple(accumulate(sorted(weights[i:], reverse=True), initial=0))
                 for i in range(len(weights) + 1))


def fixed_size(keys, weights, tables, targets, size):
    visited, pruned = 0, 0
    end = len(keys)

    def search(start, slots, unmet):
        nonlocal visited, pruned
        visited += 1
        if any(missing > table[start][slots] for table, missing in zip(tables, unmet, strict=True)):
            pruned += 1
            return None
        if slots == 0 or max(unmet) <= 0:
            return keys[start:start + slots]
        for i in range(start, end - slots + 1):
            balance = tuple(missing - row[i] for row, missing in zip(weights, unmet, strict=True))
            found = search(i + 1, slots - 1, balance)
            if found is not None:
                return (keys[i], *found)
        return None

    found = search(0, size, targets)
    return found, visited, pruned


def minimum(needs):
    """Минимум для одного условия или их совместной гарантии"""
    universe = tuple(sorted({name for need in needs for name in need.losses}))
    forced = tuple(name for name in universe if any(
        (loss := need.losses.get(name, 0)) is None or loss > need.budget for need in needs
    ))
    forced_set = set(forced)
    candidates = tuple(name for name in universe if name not in forced_set)
    requirements = []
    for need in needs:
        if need.budget < 0:
            raise ValueError(f"Недостижим сохраненный статус {need.label}")
        weights = tuple(need.losses.get(name, 0) or 0 for name in candidates)
        target = sum(weights) - need.budget
        if target > 0:
            requirements.append((need.label, weights, target))
    if not requirements:
        return Minimum(forced, forced, len(forced), (), ())

    labels, weights, targets = zip(*requirements, strict=True)
    suffix = tuple(best_suffix(row) for row in weights)
    individual = tuple(bisect_left(table[0], required) for table, required in zip(suffix, targets, strict=True))
    lower = max(individual)
    lower_claims = tuple(label for label, count in zip(labels, individual, strict=True) if count == lower)
    attempts = []
    for size in range(lower, len(candidates) + 1):
        found, nodes, pruned = fixed_size(candidates, weights, suffix, targets, size)
        attempts.append(Attempt(size + len(forced), nodes, pruned, found is not None))
        if found is not None:
            return Minimum(tuple(sorted((*forced, *found))), forced, len(forced) + lower, lower_claims, tuple(attempts))
    raise AssertionError("Все записи закреплены, сохраненный статус должен быть достижим")
