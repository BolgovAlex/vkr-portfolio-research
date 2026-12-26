"""Сводки по переходам и по общей сетке цен"""

from dataclasses import dataclass, field
from fractions import Fraction
from math import lcm

from research.hq_reviews.r48.results.sol_1.inputs import MASKS, SCOPE, expect
from research.hq_reviews.r48.results.sol_1.ladder import BUY_MICRO_PER_CENT, RULES, leftover_extrema


def ratio(value):
    value = Fraction(value)
    return f"{value.numerator}/{value.denominator}"


def vector_map(ladder, vector):
    return dict(zip(ladder.ids, vector, strict=True))


def part_record(ladder, part):
    return dict(lower_micro=ratio(part.low), upper_micro=ratio(part.high),
                lower_included="YES" if part.low_included else "NO",
                upper_included="YES" if part.high_included else "NO",
                quantities=vector_map(ladder, part.vector), reserve_micro=ladder.reserve(part.vector))


def transition_record(ladder, before, after):
    boundary = before.high
    before_sample = boundary if before.high_included else (before.low + boundary) / 2
    after_sample = boundary if after.low_included else (after.high + boundary) / 2
    return dict(
        boundary_micro=ratio(boundary), before_sample_micro=ratio(before_sample), after_sample_micro=ratio(after_sample),
        before=part_record(ladder, before), after=part_record(ladder, after),
        changes={sid: new - old for sid, old, new in zip(ladder.ids, before.vector, after.vector, strict=True)
                 if new != old},
        reserve_change_micro=ladder.reserve(after.vector) - ladder.reserve(before.vector),
    )


def summarize_transitions(context, ladder, parts):
    drops, amounts = [], []
    for before, after in zip(parts, parts[1:]):
        lost = sum(max(0, prev - new) for prev, new in zip(before.vector, after.vector, strict=True))
        reserved_drop = ladder.reserve(before.vector) - ladder.reserve(after.vector)
        if lost:
            drops.append((lost, before, after))
        if reserved_drop > 0:
            amounts.append((reserved_drop, before, after))
    most_lost = max(drops, key=lambda x: x[0], default=None)
    largest_drop = max(amounts, key=lambda x: x[0], default=None)
    sup, integer_max = leftover_extrema(ladder, parts)
    summary = dict(
        **context, intervals=len(parts), singleton_intervals=sum(p.low == p.high for p in parts),
        issue_loss_transitions=len(drops), issue_loss_boundaries=len({before.high for _, before, _ in drops}),
        total_shares_lost=sum(item[0] for item in drops), max_shares_lost=most_lost[0] if most_lost else 0,
        reserve_drop_transitions=len(amounts), reserve_drop_boundaries=len({before.high for _, before, _ in amounts}),
        sum_reserve_drops_micro=sum(item[0] for item in amounts),
        max_reserve_drop_micro=largest_drop[0] if largest_drop else 0,
        shortfall_leftover_sup_micro=ratio(sup[0]) if sup else "",
        shortfall_leftover_sup_attained=("YES" if sup[1] else "NO") if sup else "",
        shortfall_leftover_max_micro=ratio(sup[0]) if sup and sup[1] else "",
        shortfall_leftover_integer_max_micro=integer_max[0] if integer_max else None,
    )
    evidence = dict(
        **context,
        max_issue_loss=transition_record(ladder, most_lost[1], most_lost[2]) if most_lost else None,
        max_reserve_drop=transition_record(ladder, largest_drop[1], largest_drop[2]) if largest_drop else None,
        leftover_sup=dict(value_micro=ratio(sup[0]), attained=sup[1], cash_micro=ratio(sup[2]),
                          interval=part_record(ladder, sup[3])) if sup else None,
        leftover_integer_max=dict(value_micro=integer_max[0], cash_micro=integer_max[1],
                                  quantities=vector_map(ladder, integer_max[2].vector)) if integer_max else None,
    )
    return summary, evidence


@dataclass
class Sizing:
    packets: set = field(default_factory=set)
    full: int = 0
    max_removed: tuple[int, int] = (-1, 0)
    min_unused: tuple[int, int] | None = None
    max_unused: tuple[int, int] | None = None

    def observe(self, packet, removed, unused, mask):
        self.packets.add(packet)
        self.full += removed == 0
        if removed > self.max_removed[0]:
            self.max_removed = removed, mask
        if self.min_unused is None or unused < self.min_unused[0]:
            self.min_unused = unused, mask
        if self.max_unused is None or unused > self.max_unused[0]:
            self.max_unused = unused, mask

    def as_row(self, context):
        assert self.min_unused is not None and self.max_unused is not None
        return dict(
            **context, mask_count=MASKS, full_count=self.full, distinct_packets=len(self.packets),
            max_removed_shares=self.max_removed[0], max_removed_mask=self.max_removed[1],
            min_unused_micro=self.min_unused[0], min_unused_mask=self.min_unused[1],
            max_unused_micro=self.max_unused[0], max_unused_mask=self.max_unused[1],
        )


def allocations(ladder, cash, allocate):
    orders = list(ladder.orders)
    return tuple(tuple(selected[s] for s in ladder.ids)
                 for selected in (allocate(cash, orders, rule) for rule in RULES))


def deviation(ladder, cash, vector, common_qty):
    """Числитель средней абсолютной ошибки долей на общей решетке"""
    scaled_cash = min(cash, ladder.full) * common_qty
    return sum(abs(count * (common_qty // qty) * ladder.full - scaled_cash)
               for count, qty in zip(vector, ladder.q, strict=True))


def describe_mask(design, model, payout, mask, allocate):
    ladder = design.ladder
    cash = design.cash(payout, mask)
    packets = allocations(ladder, cash, allocate)
    common = lcm(*ladder.q)
    denominator = common * ladder.full * len(ladder.q)
    rows = {}
    for rule, vector in zip(RULES, packets, strict=True):
        reserve = ladder.reserve(vector)
        rows[rule] = dict(
            quantities=vector_map(ladder, vector), reserve_micro=reserve, unused_micro=cash - reserve,
            removed_shares=sum(ladder.q) - sum(vector),
            mean_absolute_share_error=ratio(Fraction(deviation(ladder, cash, vector, common), denominator)),
        )
    return dict(
        model=model, payout=payout, mask=mask, cash_micro=cash, full_reserve_micro=ladder.full,
        coefficient=ratio(Fraction(min(cash, ladder.full), ladder.full)), scope=SCOPE, packets=rows,
    )


def summarize_masks(design, model, payout, costs, lookups, allocate):
    ladder = design.ladder
    common = lcm(*ladder.q)
    full_shares = sum(ladder.q)
    stats = {rule: Sizing() for rule in RULES}
    added_count, retained_from_floor_cents, removed_floor_cents = 0, 0, 0
    max_return = (0, 0)
    tradeoff = None
    for mask, cost in enumerate(costs):
        cash = design.archive_cash[payout] - cost
        floor_pack, remainder_pack = allocations(ladder, cash, allocate)
        reserves = tuple(ladder.reserve(vector) for vector in (floor_pack, remainder_pack))
        for rule, vector, reserve in zip(RULES, (floor_pack, remainder_pack), reserves, strict=True):
            expect(vector == lookups[rule].at(cash) and reserve <= cash,
                   "аналитический пакет или резерв расходится на маске", (model, payout, rule, mask))
            stats[rule].observe(vector, full_shares - sum(vector), cash - reserve, mask)
        returned = (reserves[1] - reserves[0]) // BUY_MICRO_PER_CENT
        removed = (ladder.full - reserves[0]) // BUY_MICRO_PER_CENT
        retained_from_floor_cents += returned
        removed_floor_cents += removed
        if returned:
            added_count += 1
            if returned > max_return[0]:
                max_return = returned, mask
            error_delta = deviation(ladder, cash, remainder_pack, common) - deviation(ladder, cash, floor_pack, common)
            if error_delta > 0:
                candidate = error_delta, returned, -mask
                if tradeoff is None or candidate > tradeoff:
                    tradeoff = candidate
    context = dict(model=model, payout=payout, scope=SCOPE)
    summaries = [stats[rule].as_row(context | {"rule": rule}) for rule in RULES]
    comparison = dict(
        **context, mask_count=MASKS, masks_with_added_shares=added_count,
        floor_removed_limit_nominal_cents=removed_floor_cents,
        returned_limit_nominal_cents=retained_from_floor_cents,
        returned_fraction=ratio(Fraction(retained_from_floor_cents, removed_floor_cents)) if removed_floor_cents else "",
        max_returned_limit_nominal_cents=max_return[0], max_returned_mask=max_return[1] if added_count else None,
        tradeoff_mask=-tradeoff[2] if tradeoff else None,
    )
    evidence = {
        "largest_return": describe_mask(design, model, payout, max_return[1], allocate) if added_count else None,
        "tradeoff": describe_mask(design, model, payout, -tradeoff[2], allocate) if tradeoff else None,
    }
    return summaries, comparison, evidence
