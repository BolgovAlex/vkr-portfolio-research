"""Независимые снимки счета и сдвиги учебных отметок R104"""

import csv
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from boundaries import intersection, neutral_hold_claim, next_claim, unchanged_price_bands
from markowitz import MICRO_PER_CENT, N_CAP, target


START_OLD = (1000, 0)
CASH = 90_000_000_000
CLAIM = 422_880_000
SHOCKS = tuple(
    (asset, unit, direction)
    for asset in (0, 1)
    for unit in ("CENT", "BP10")
    for direction in (-1, 1)
)
ASSETS = ("A", "B")
MONTHS = tuple(f"{year}-{month:02d}" for year in range(1997, 2022) for month in range(1, 13))


@dataclass(frozen=True, slots=True)
class Signal:
    month: str
    marks: tuple[int, int]
    codes: str


@dataclass(frozen=True, slots=True)
class Observation:
    marks: tuple[int, int]
    nav: int
    targets: tuple[int, int]
    order: tuple[int, int]

    @property
    def gross(self):
        return sum(abs(q) * p for q, p in zip(self.order, self.marks)) * MICRO_PER_CENT

    @property
    def signed(self):
        return sum(q * p for q, p in zip(self.order, self.marks)) * MICRO_PER_CENT


def read_signals(path):
    out = []
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            month, codes = row["month"], row["h"]
            values = (row["mark_a"], row["mark_b"])
            if not all(values) or not codes:
                raise ValueError(f"UNKNOWN: неполный учебный сигнал {month}")
            try:
                marks = tuple(map(int, values))
            except ValueError as error:
                raise ValueError(f"STOP: отметка вне целого формата {month}") from error
            out.append(Signal(month, marks, codes))
    if tuple(s.month for s in out) != MONTHS:
        raise ValueError("STOP: учебная ось должна содержать 300 последовательных месяцев")
    return out


def evaluate(codes, marks, claim=0):
    nav = CASH + claim + sum(q * p for q, p in zip(START_OLD, marks)) * MICRO_PER_CENT
    desired = target(nav, START_OLD, codes, marks)
    return Observation(marks, nav, desired, tuple(q - old for q, old in zip(desired, START_OLD)))


def shift(mark, unit, direction):
    if unit == "CENT":
        return mark + direction
    if unit == "BP10":
        return (mark * (10_000 + 10 * direction) + 5_000) // 10_000
    raise ValueError("STOP: неизвестная величина сдвига")


def price_case(signal, base, axis, unit, direction):
    other = 1 - axis
    marks = list(base.marks)
    marks[axis] = shift(marks[axis], unit, direction)
    changed = evaluate(signal.codes, tuple(marks))
    a, b = [v - u for u, v in zip(base.order, changed.order)]
    own, cross = (a, b) if axis == 0 else (b, a)
    quantity_value = sum(
        (abs(v) - abs(u)) * p for u, v, p in zip(base.order, changed.order, base.marks)
    ) * MICRO_PER_CENT
    price_value = abs(changed.order[axis]) * (changed.marks[axis] - base.marks[axis]) * MICRO_PER_CENT
    return dict(
        month=signal.month, h=signal.codes, moved_asset=ASSETS[axis], shock=unit, direction=direction,
        shift_cents=changed.marks[axis] - base.marks[axis],
        mark_a=changed.marks[0], mark_b=changed.marks[1],
        nav_micro=changed.nav, nav_delta_micro=changed.nav-base.nav,
        target_a=changed.targets[0], target_b=changed.targets[1], order_a=changed.order[0], order_b=changed.order[1],
        delta_order_a=a, delta_order_b=b, own_delta=own, cross_delta=cross,
        own_changed=int(own != 0), cross_changed=int(cross != 0),
        gross_order_micro=changed.gross, gross_delta_micro=changed.gross-base.gross,
        gross_quantity_effect_micro=quantity_value, gross_price_effect_micro=price_value,
        own_gross_delta_micro=(abs(changed.order[axis]) * changed.marks[axis]
                               - abs(base.order[axis]) * base.marks[axis]) * MICRO_PER_CENT,
        cross_gross_delta_micro=(abs(changed.order[other])-abs(base.order[other]))
                                * base.marks[other] * MICRO_PER_CENT,
        signed_order_micro=changed.signed, signed_delta_micro=changed.signed-base.signed,
    )


def price_band(signal, base, axis):
    own, cross = unchanged_price_bands(base.nav, START_OLD, signal.codes, base.marks, axis)
    same = intersection(own, cross)
    return dict(
        month=signal.month, h=signal.codes, moved_asset=ASSETS[axis], mark_cents=base.marks[axis],
        target_a=base.targets[0], target_b=base.targets[1],
        own_from_cents=own[0], own_through_cents=own[1], cross_from_cents=cross[0], cross_through_cents=cross[1],
        both_from_cents=same[0], both_through_cents=same[1],
    )


def claim_case(signal, base):
    changed = evaluate(signal.codes, signal.marks, CLAIM)
    a, b = [v - u for u, v in zip(base.order, changed.order)]
    next_a, next_b = (
        next_claim(base.nav, START_OLD, signal.codes, signal.marks, axis)
        for axis in (0, 1)
    )
    hold = (
        neutral_hold_claim(base.nav, START_OLD, signal.codes, signal.marks, 0)
        if signal.codes[0] == "N" else None
    )
    return dict(
        month=signal.month, h=signal.codes, claim_micro=CLAIM, cash_micro=CASH, nav_micro=changed.nav,
        target_a=changed.targets[0], target_b=changed.targets[1],
        order_a=changed.order[0], order_b=changed.order[1], delta_order_a=a, delta_order_b=b,
        next_claim_a_exact_micro=next_a, next_claim_b_exact_micro=next_b,
        next_claim_a_min_micro=ceil(next_a) if next_a is not None else None,
        next_claim_b_min_micro=ceil(next_b) if next_b is not None else None,
        neutral_a_hold_exact_micro=hold, neutral_a_hold_min_micro=ceil(hold) if hold is not None else None,
        gross_order_micro=changed.gross, gross_delta_micro=changed.gross-base.gross,
        signed_order_micro=changed.signed, signed_delta_micro=changed.signed-base.signed,
    )


def baseline(signal, item):
    return dict(
        month=signal.month, h=signal.codes, mark_a=item.marks[0], mark_b=item.marks[1],
        old_a=START_OLD[0], old_b=START_OLD[1], cash_micro=CASH, claim_micro=0, nav_micro=item.nav,
        target_a=item.targets[0], target_b=item.targets[1], order_a=item.order[0], order_b=item.order[1],
        gross_order_micro=item.gross, signed_order_micro=item.signed,
    )


def aggregate_prices(rows):
    changed = Counter()
    for row in rows:
        a, b = row["own_changed"], row["cross_changed"]
        changed["changed"] += int(bool(a or b))
        changed["own"] += a
        changed["cross"] += b
        changed["own_only"] += int(bool(a and not b))
        changed["cross_only"] += int(bool(b and not a))
        changed["both"] += int(bool(a and b))
        changed["nominal"] += int(row["gross_delta_micro"] != 0)
    return dict(
        moved_asset=rows[0]["moved_asset"], shock=rows[0]["shock"], direction=rows[0]["direction"],
        n=len(rows), changed=changed["changed"], changed_share=Fraction(changed["changed"], len(rows)),
        own_changed=changed["own"], own_share=Fraction(changed["own"], len(rows)),
        cross_changed=changed["cross"], cross_share=Fraction(changed["cross"], len(rows)),
        own_only=changed["own_only"], cross_only=changed["cross_only"], both=changed["both"],
        own_abs_shares=sum(abs(r["own_delta"]) for r in rows),
        cross_abs_shares=sum(abs(r["cross_delta"]) for r in rows),
        delta_shares_a=sum(r["delta_order_a"] for r in rows), delta_shares_b=sum(r["delta_order_b"] for r in rows),
        gross_nominal_changed=changed["nominal"], gross_delta_micro=sum(r["gross_delta_micro"] for r in rows),
        gross_absolute_delta_micro=sum(abs(r["gross_delta_micro"]) for r in rows),
        gross_quantity_effect_micro=sum(r["gross_quantity_effect_micro"] for r in rows),
        gross_price_effect_micro=sum(r["gross_price_effect_micro"] for r in rows),
        own_gross_delta_micro=sum(r["own_gross_delta_micro"] for r in rows),
        cross_gross_delta_micro=sum(r["cross_gross_delta_micro"] for r in rows),
        signed_delta_micro=sum(r["signed_delta_micro"] for r in rows),
        min_shift_cents=min(r["shift_cents"] for r in rows), max_shift_cents=max(r["shift_cents"] for r in rows),
    )


def hold_boundary(claim):
    neutral = Fraction(*N_CAP)
    return neutral * Fraction(CASH + claim, START_OLD[0] * MICRO_PER_CENT) / (1 - neutral)


def examples(signals, baselines, claims):
    out = []
    for amount in (0, CLAIM):
        edge = hold_boundary(amount)
        for p in (floor(edge), floor(edge)+1):
            item = evaluate("ND", (p, 2000), amount)
            out.append(dict(
                case="N_HOLD_PRICE", month=None, h="ND", mark_a=p, mark_b=2000,
                cash_micro=CASH, claim_micro=amount, nav_micro=item.nav,
                target_a=item.targets[0], target_b=item.targets[1], order_a=item.order[0], order_b=item.order[1],
            ))

    a_first = next((r for r in claims if r["delta_order_a"] or r["delta_order_b"]), None)
    neutral_first = next((r for r in claims if r["h"][0] == "N" and r["delta_order_a"]), None)
    neutral_low = min((s for s in signals if s.codes[0] == "N"), key=lambda s: s.marks[0], default=None)
    sig_by_month = {s.month: s for s in signals}
    checks = []
    if a_first is not None:
        checks.append(("FIRST_CHANGED_CLAIM", sig_by_month[a_first["month"]], min(
            n for n in (a_first["next_claim_a_min_micro"], a_first["next_claim_b_min_micro"]) if n is not None
        )))
    if neutral_first is not None:
        checks.append(("FIRST_NEUTRAL_A_CLAIM", sig_by_month[neutral_first["month"]],
                       neutral_first["next_claim_a_min_micro"]))
    if neutral_low is not None:
        checks.append(("LOWEST_NEUTRAL_A_HOLD", neutral_low, ceil(neutral_hold_claim(
            baselines[neutral_low.month].nav, START_OLD, neutral_low.codes, neutral_low.marks, 0
        ))))
    for name, signal, amount in checks:
        if amount <= 0:
            continue
        for claim in (amount-1, amount):
            item = evaluate(signal.codes, signal.marks, claim)
            out.append(dict(
                case=name, month=signal.month, h=signal.codes, mark_a=signal.marks[0], mark_b=signal.marks[1],
                cash_micro=CASH, claim_micro=claim, nav_micro=item.nav,
                target_a=item.targets[0], target_b=item.targets[1], order_a=item.order[0], order_b=item.order[1],
            ))
    return out


def analyze(signals):
    bases = {s.month: evaluate(s.codes, s.marks) for s in signals}
    orders = [baseline(s, bases[s.month]) for s in signals]
    grouped = [
        [price_case(s, bases[s.month], axis, unit, direction) for s in signals]
        for axis, unit, direction in SHOCKS
    ]
    prices = [row for group in grouped for row in group]
    bands = [price_band(s, bases[s.month], axis) for s in signals for axis in (0, 1)]
    claims = [claim_case(s, bases[s.month]) for s in signals]
    return dict(
        baseline=orders, price_sensitivity=prices, price_summary=[aggregate_prices(group) for group in grouped],
        price_bounds=bands, claim_sensitivity=claims, call_examples=examples(signals, bases, claims),
    )
