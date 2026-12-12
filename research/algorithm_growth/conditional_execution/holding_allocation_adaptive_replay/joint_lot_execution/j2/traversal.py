"""Полный групповой перебор номинально допустимых лотов J2."""

from dataclasses import dataclass
from operator import itemgetter

from ...marked_budget_frontier import search as p27

COUNTER_VERSION = "j2-work-v1"


@dataclass(frozen=True)
class SearchLimits:
    names: int = p27.MAX_NAMES
    target: int = p27.MAX_TARGET_CENTS
    shifts: int = p27.MAX_SUPPORT_SHIFTS
    work: int = 2_000_000
    vectors: int = 1_000_000


class SearchStopped(RuntimeError):
    """Перебор завершился без полного списка."""


def counters():
    return {
        "counter_version": COUNTER_VERSION,
        "work": 0,
        "group_roots": [0, 0],
        "group_shifts": [0, 0],
        "group_trials": [0, 0],
        "group_leaves": [0, 0],
        "pair_trials": 0,
        "nominal_rejected": 0,
        "enumerated_vectors": 0,
    }


class Traversal:
    def __init__(self, buys, target, budgets, allowance, limits, receipt):
        self.target = target
        self.allowance = allowance
        self.limits = limits
        self.receipt = receipt
        self.bounds = [
            (max(0, budget - allowance), min(target, budget + allowance))
            for budget in budgets
        ]
        self.indices = [
            tuple(i for i, buy in enumerate(buys) if buy.group == group)
            for group in range(2)
        ]
        self.buys = buys

    def tick(self):
        if self.receipt["work"] >= self.limits.work:
            raise SearchStopped("j2_work_limit")
        self.receipt["work"] += 1

    def leaves(self, group, units):
        indices = self.indices[group]
        terms = [(self.buys[i].mark_cents, self.buys[i].cap, units[i]) for i in indices]
        lower, upper = self.bounds[group]
        size = len(terms)
        reach = [0] * size + [1]
        mask = (1 << (upper + 1)) - 1
        for depth in reversed(range(size)):
            price, cap, _ = terms[depth]
            attainable = 0
            for q in range(min(cap, self.target // price) + 1):
                self.tick()
                self.receipt["group_shifts"][group] += 1
                offset = q * price
                if offset <= upper:
                    attainable |= reach[depth + 1] << offset
            reach[depth] = attainable & mask

        result = []
        path = [0] * size

        def visit(depth, subtotal, reserve):
            if depth == size:
                result.append((subtotal, reserve, tuple(path)))
                self.receipt["group_leaves"][group] += 1
                return
            price, cap, unit = terms[depth]
            for q in range(min(cap, (upper - subtotal) // price) + 1):
                self.tick()
                self.receipt["group_trials"][group] += 1
                current = subtotal + q * price
                high = upper - current
                low = max(0, lower - current)
                if (reach[depth + 1] >> low) & ((1 << (high - low + 1)) - 1):
                    path[depth] = q
                    visit(depth + 1, current, reserve + q * unit)

        self.tick()
        self.receipt["group_roots"][group] += 1
        if lower == 0 or reach[0] >> lower:
            visit(0, 0, 0)
        return result

    def candidates(self, units):
        left = self.leaves(0, units)
        right = self.leaves(1, units)
        order = self.indices[0] + self.indices[1]
        global_order = tuple(sorted(range(len(order)), key=order.__getitem__))
        # Пустые группы и единственное имя сохраняют тип кортежа
        reorder = (
            None if order == tuple(range(len(order))) else itemgetter(*global_order)
        )
        lower = self.target - self.allowance
        for left_total, left_reserve, left_lots in left:
            for right_total, right_reserve, right_lots in right:
                self.tick()
                self.receipt["pair_trials"] += 1
                total = left_total + right_total
                if not lower <= total <= self.target:
                    self.receipt["nominal_rejected"] += 1
                    continue
                if self.receipt["enumerated_vectors"] >= self.limits.vectors:
                    raise SearchStopped("j2_vector_limit")
                self.receipt["enumerated_vectors"] += 1
                lots = left_lots + right_lots
                yield (
                    total,
                    left_reserve + right_reserve,
                    reorder(lots) if reorder else lots,
                )

    def check_complete(self):
        result = self.receipt
        leaves = result["group_leaves"]
        pairs = result["pair_trials"]
        if (
            result["group_roots"] != [1, 1]
            or sum(result["group_shifts"]) != result["support_shifts"]
            or pairs != leaves[0] * leaves[1]
            or pairs != result["nominal_rejected"] + result["enumerated_vectors"]
            or result["work"]
            != 2 + sum(result["group_shifts"]) + sum(result["group_trials"]) + pairs
        ):
            raise SearchStopped("j2_counter_mismatch")
