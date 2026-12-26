"""Точные границы общей доступности выплат и выручки."""

from fractions import Fraction
from itertools import combinations
from typing import NamedTuple

PER = 10_000
ZERO_BOOK = "ZERO_FLOOR"


class Line(NamedTuple):
    constant: Fraction
    fee: Fraction
    paid: Fraction

    def value(self, fee, payment_share):
        return self.constant + self.fee * fee + self.paid * payment_share

    def minus(self, other):
        return Line(*(a-b for a, b in zip(self, other)))


ZERO = Line(0, 0, 0)


def sales_lines(cases):
    lines = {ZERO_BOOK: ZERO}
    for c in cases:
        if c.release_units:
            scale = c.release_units
            lines[c.model] = Line(
                Fraction(PER*c.locked_units-c.starting_cash, scale),
                Fraction(c.locked_units, scale),
                Fraction(-c.paid, scale),
            )
    return lines


def maximum(lines, fee, share):
    values = {model: line.value(fee, share) for model, line in lines.items()}
    lower = max(values.values())
    return lower, " ".join(model for model, value in values.items() if value == lower)


def required_sales_share(cases, fee, payment_share):
    blocked = [c.model for c in cases if not c.release_units and c.free(fee, payment_share, 0) < 0]
    if blocked:
        return None, " ".join(blocked)
    lower, binding = maximum(sales_lines(cases), fee, payment_share)
    return Fraction(lower, PER-fee), binding


def minimum_payment_share(cases, fee):
    charges = {ZERO_BOOK: Fraction(0)}
    blocked = []
    for c in cases:
        deficit = -c.free(fee, 0, 1)
        if c.paid:
            charges[c.model] = Fraction(deficit, c.paid)
        elif deficit > 0:
            blocked.append(c.model)
    if blocked:
        return None, " ".join(blocked)
    result = max(charges.values())
    return result, " ".join(model for model, value in charges.items() if value == result)


def fixed_segments(cases, fee):
    left, x_binding = minimum_payment_share(cases, fee)
    sales, y_binding = required_sales_share(cases, fee, 1)
    if left is None or left > 1:
        return [dict(status="IMPOSSIBLE", raw_minimum_payment_share=left, binding_payment_book=x_binding,
                     required_sales_share_at_all_payments=sales, binding_book=y_binding)]
    if not any(c.release_units for c in cases):
        return [dict(status="FEASIBLE", payment_share_lo=left, payment_share_hi=1, sales_share_lo=0, sales_share_hi=0,
                     binding_payment_book=x_binding, binding_book="NO_RELEASED_SALES")]

    lines = sales_lines(cases)
    cuts = {left, Fraction(1)}
    for a, b in combinations(lines.values(), 2):
        delta = a.minus(b)
        if delta.paid:
            point = Fraction(-delta.value(fee, 0), delta.paid)
            if left < point < 1:
                cuts.add(point)
    ordered = sorted(cuts)
    spans = list(zip(ordered, ordered[1:])) or [(left, left)]
    merged = []
    for lo, hi in spans:
        _, book = maximum(lines, fee, (lo+hi)/2)
        if merged and merged[-1][2] == book:
            lo = merged.pop()[0]
        merged.append((lo, hi, book))
    return [
        dict(
            status="FEASIBLE", payment_share_lo=lo, payment_share_hi=hi,
            sales_share_lo=required_sales_share(cases, fee, lo)[0], sales_share_hi=required_sales_share(cases, fee, hi)[0],
            binding_payment_book=x_binding, binding_book=book,
            binding_at_lo=maximum(lines, fee, lo)[1], binding_at_hi=maximum(lines, fee, hi)[1],
        )
        for lo, hi, book in merged
    ]


def availability_grid(cases, fee):
    rows = []
    for share in (Fraction(0), Fraction(1, 2), Fraction(1)):
        need, binding = required_sales_share(cases, fee, share)
        rows.append(dict(
            payment_share=share, raw_minimum_sales_share=need, binding_book=binding,
            status="FEASIBLE" if need is not None and need <= 1 else "IMPOSSIBLE",
            released_sales_channel="AVAILABLE_IN_MODEL" if any(c.release_units for c in cases) else "ZERO",
            **{f"{c.model}_free_with_all_sales_micro": c.free(fee, share, 1) for c in cases},
        ))
    return rows


def fee_interval(constraints):
    lo, hi = Fraction(0), Fraction(50)
    for constant, coefficient in constraints:
        if coefficient > 0:
            lo = max(lo, Fraction(-constant, coefficient))
        elif coefficient < 0:
            hi = min(hi, Fraction(-constant, coefficient))
        elif constant < 0:
            return None
    return (lo, hi) if lo <= hi else None


def continuous_january(cases):
    lines = {ZERO_BOOK: (Fraction(0), Fraction(0))}
    hard = []
    for c in cases:
        if c.paid:
            lines[c.model] = (Fraction(PER*c.locked_units-c.starting_cash, c.paid), Fraction(c.locked_units, c.paid))
        else:
            hard.append((c.starting_cash-PER*c.locked_units, -c.locked_units))
    result = []
    for name, (intercept, slope) in lines.items():
        feasible = fee_interval([
            *hard, (1-intercept, -slope),
            *((intercept-other_a, slope-other_b) for other_a, other_b in lines.values()),
        ])
        if feasible is not None:
            lo, hi = feasible
            result.append(dict(
                status="FEASIBLE", fee_bp_lo=lo, fee_bp_hi=hi, includes_lo=True, includes_hi=True,
                binding_book=name, payment_share_lo=intercept+slope*lo, payment_share_hi=intercept+slope*hi,
                payment_share_intercept=intercept, payment_share_per_fee_bp=slope,
            ))
    if result:
        last = max(row["fee_bp_hi"] for row in result)
        if last < 50:
            result.append(dict(status="IMPOSSIBLE", fee_bp_lo=last, fee_bp_hi=50, includes_lo=False, includes_hi=True))
    else:
        result.append(dict(status="IMPOSSIBLE", fee_bp_lo=0, fee_bp_hi=50, includes_lo=True, includes_hi=True))
    return sorted(result, key=lambda row: (row["fee_bp_lo"], row["fee_bp_hi"]))


def clip_polygon(poly, line):
    if not poly:
        return ()
    out = []
    for left, right in zip(poly, (*poly[1:], poly[0])):
        a = line.value(*left)
        b = line.value(*right)
        if a >= 0:
            out.append(left)
        if (a < 0 < b) or (b < 0 < a):
            at = Fraction(a, a-b)
            out.append(tuple(x+(y-x)*at for x, y in zip(left, right)))
    return tuple(dict.fromkeys(out))


def continuous_february(cases):
    lines = sales_lines(cases)
    cap = Line(PER, -1, 0)
    box = tuple((Fraction(b), Fraction(x)) for b, x in ((0, 0), (50, 0), (50, 1), (0, 1)))
    hard = [Line(c.starting_cash-PER*c.locked_units, -c.locked_units, c.paid) for c in cases if not c.release_units]
    output = []
    for name, line in lines.items():
        poly = box
        for constraint in (*hard, cap.minus(line), *(line.minus(other) for other in lines.values())):
            poly = clip_polygon(poly, constraint)
        if not poly:
            output.append(dict(binding_book=name, status="NO_FEASIBLE_REGION"))
        for index, (fee, share) in enumerate(poly, 1):
            output.append(dict(
                binding_book=name, status="FEASIBLE", vertex=index, fee_bp=fee, payment_share=share,
                min_sales_share=Fraction(line.value(fee, share), PER-fee),
                normalized_intercept=line.constant, normalized_fee_slope=line.fee, normalized_payment_slope=line.paid,
            ))
    return output
