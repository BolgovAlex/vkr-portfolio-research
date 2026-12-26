"""Разбиение, равенства и интервалы признания в точной арифметике."""

from fractions import Fraction
from itertools import permutations
from typing import NamedTuple

BOX = tuple((Fraction(x), Fraction(y)) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)))


class Form(NamedTuple):
    cash: int
    proceeds: int
    claims: int

    def value(self, x, y):
        return self.cash + self.proceeds * x + self.claims * y

    def minus(self, other):
        return Form(*(a - b for a, b in zip(self, other)))


def midpoint(left, right):
    return tuple(Fraction(a + b, 2) for a, b in zip(left, right))


def zero_between(line, left, right):
    a, b = line.value(*left), line.value(*right)
    if a * b < 0:
        fraction = Fraction(a, a - b)
        return tuple(v + (w - v) * fraction for v, w in zip(left, right))
    return None


def clip(poly, line):
    if not poly:
        return ()
    out = []
    for left, right in zip(poly, (*poly[1:], poly[0])):
        if line.value(*left) >= 0:
            out.append(left)
        middle = zero_between(line, left, right)
        if middle is not None:
            out.append(middle)
    return tuple(dict.fromkeys(out))


def area(poly):
    if len(poly) < 3:
        return Fraction(0)
    twice = sum(a[0] * b[1] - a[1] * b[0] for a, b in zip(poly, (*poly[1:], poly[0])))
    return abs(twice) / 2


def ranking(forms, x, y):
    values = {m: f.value(x, y) for m, f in forms.items()}
    groups = []
    for model in sorted(forms, key=lambda m: (-values[m], m)):
        if groups and values[groups[-1][0]] == values[model]:
            groups[-1].append(model)
        else:
            groups.append([model])
    return ">".join("=".join(group) for group in groups)


def polygon_rows(forms):
    rows = []
    for order in permutations(forms):
        wanted = ">".join(order)
        cell = BOX
        for first, second in zip(order, order[1:]):
            cell = clip(cell, forms[first].minus(forms[second]))
        measure = area(cell)
        if measure > 0:
            x, y = (sum(column, Fraction(0)) / len(cell) for column in zip(*cell))
            if ranking(forms, x, y) == wanted:
                rows.append(dict(
                    order=wanted, region_status="STRICT_REGION", area=measure,
                    vertices=" ".join(f"{a},{b}" for a, b in cell), witness_x=x, witness_y=y,
                    **{f"{m}_witness_value_micro": f.value(x, y) for m, f in forms.items()},
                ))
                continue
        rows.append(dict(
            order=wanted, region_status="TIE_ONLY_CLOSURE" if cell else "EMPTY",
            area=0, vertices=None,
        ))
    return rows


def pair_forms(forms, pairs):
    return {f"{a}-{b}": forms[a].minus(forms[b]) for a, b in pairs}


def boundary_rows(forms, pairs):
    gaps = pair_forms(forms, pairs)
    rows = []
    for pair, line in gaps.items():
        key = dict(pair=pair, cash_micro=line.cash, proceeds_micro=line.proceeds, claims_micro=line.claims)
        if not any(line):
            rows.append(dict(**key, boundary_status="WHOLE_SQUARE"))
            continue
        points = {p for p in BOX if line.value(*p) == 0}
        for left, right in zip(BOX, (*BOX[1:], BOX[0])):
            middle = zero_between(line, left, right)
            if middle is not None:
                points.add(middle)
        if not points:
            rows.append(dict(**key, boundary_status="EMPTY"))
            continue
        endpoints = sorted(points)
        if len(endpoints) > 1:
            for other in gaps.values():
                cross = zero_between(other, endpoints[0], endpoints[-1])
                if cross is not None:
                    points.add(cross)
        ordered = sorted(points)
        for left, right in (list(zip(ordered, ordered[1:])) or [(ordered[0], ordered[0])]):
            x, y = midpoint(left, right)
            rows.append(dict(
                **key, boundary_status="POINT" if left == right else "SEGMENT",
                x_lo=left[0], y_lo=left[1], x_hi=right[0], y_hi=right[1],
                witness_x=x, witness_y=y,
                order_at_lo=ranking(forms, *left), order_on_boundary=ranking(forms, x, y),
                order_at_hi=ranking(forms, *right),
                **{f"{m}_witness_value_micro": f.value(x, y) for m, f in forms.items()},
            ))
    return rows


def atoms(cuts):
    ordered = sorted({Fraction(0), Fraction(1), *(x for x in cuts if 0 < x < 1)})
    for index, lo in enumerate(ordered):
        yield lo, lo, True, lo
        if index + 1 < len(ordered):
            hi = ordered[index + 1]
            yield lo, hi, False, (lo + hi) / 2


def interval_fields(lo, hi, point):
    return dict(x_lo=lo, x_hi=hi, includes_lo=point, includes_hi=point)


def edge_rows(forms, pairs):
    gaps = pair_forms(forms, pairs)
    rows = []
    for share in (0, 1):
        cuts = [Fraction(-g.value(0, share), g.proceeds) for g in gaps.values() if g.proceeds]
        for lo, hi, point, sample in atoms(cuts):
            rows.append(dict(
                y=share, **interval_fields(lo, hi, point), witness_x=sample, order=ranking(forms, sample, share),
                **{f"{m}_witness_value_micro": f.value(sample, share) for m, f in forms.items()},
            ))
    return rows


def sign(value):
    return (value > 0) - (value < 0)


def sign_text(signs):
    return " ".join(name for n, name in ((-1, "NEGATIVE"), (0, "EQUAL"), (1, "POSITIVE")) if n in signs)


def present_keys(mask, events):
    return tuple(key for bit, key in enumerate(events) if mask & (1 << bit))


def minimal_changes(masks):
    return [mask for mask in masks if not any(other != mask and other & mask == other for other in masks)]


def subset_tables(line, events, effects):
    ceiling_mask = (1 << len(events)) - 1
    amounts = [
        sum(amount for bit, amount in enumerate(effects) if mask & (1 << bit))
        for mask in range(ceiling_mask + 1)
    ]
    if amounts[-1] != line.claims:
        raise ValueError("STOP: суммы событий расходятся с разностью требований. Результат UNKNOWN")
    cuts = [Fraction(-line.cash - amount, line.proceeds) for amount in set(amounts)] if line.proceeds else []
    intervals, switches = [], []
    for lo, hi, point, x in atoms(cuts):
        price_gap = line.value(x, 0)
        values = [price_gap + amount for amount in amounts]
        expected = sign(values[-1])
        signs = [sign(value) for value in values]
        new = [mask for mask, item in enumerate(signs) if item != expected]
        reversed_sign = [mask for mask in new if signs[mask] * expected < 0]
        all_y = (price_gap, price_gap + line.claims)
        y_low, y_high = min(all_y), max(all_y)
        y_signs = {sign(value) for value in all_y}
        if y_low <= 0 <= y_high:
            y_signs.add(0)
        key = interval_fields(lo, hi, point)
        intervals.append(dict(
            **key, witness_x=x, full_sign=sign_text({expected}),
            subset_status="INVARIANT" if len(set(signs)) == 1 else "EVENT_DEPENDENT",
            subset_signs=sign_text(set(signs)), continuous_y_signs=sign_text(y_signs),
            negative_masks=signs.count(-1), equal_masks=signs.count(0), positive_masks=signs.count(1),
            changed_masks=len(new), strict_reversal_masks=len(reversed_sign),
            min_gap_at_witness_micro=min(values), max_gap_at_witness_micro=max(values),
            minimum_omissions_for_change=min(((ceiling_mask ^ mask).bit_count() for mask in new), default=None),
            minimum_omissions_for_strict_reversal=min(((ceiling_mask ^ mask).bit_count() for mask in reversed_sign), default=None),
        ))
        for basis in ("OMIT", "RETAIN"):
            candidates = [ceiling_mask ^ mask if basis == "OMIT" else mask for mask in new]
            for bits in sorted(minimal_changes(candidates), key=lambda m: (m.bit_count(), present_keys(m, events))):
                kept = ceiling_mask ^ bits if basis == "OMIT" else bits
                switches.append(dict(
                    **key, witness_x=x, minimality_basis=basis, event_count=bits.bit_count(),
                    event_keys=" ".join(present_keys(bits, events)) or "EMPTY",
                    recognized_mask=kept, full_gap_micro=values[-1], masked_gap_micro=values[kept],
                    change="STRICT_REVERSAL" if expected * signs[kept] < 0 else
                           "FROM_TIE" if expected == 0 else "TO_TIE",
                ))
    lo_mask = min(range(len(amounts)), key=lambda m: (amounts[m], m.bit_count(), present_keys(m, events)))
    hi_mask = min(range(len(amounts)), key=lambda m: (-amounts[m], m.bit_count(), present_keys(m, events)))
    lo_x, hi_x = (1, 0) if line.proceeds < 0 else (0, 1)
    envelope = dict(
        min_subset_claims_gap_micro=amounts[lo_mask], min_subset_mask=lo_mask,
        max_subset_claims_gap_micro=amounts[hi_mask], max_subset_mask=hi_mask,
        min_common_y_claims_gap_micro=min(0, line.claims), max_common_y_claims_gap_micro=max(0, line.claims),
        minimum_micro=line.value(lo_x, 0) + amounts[lo_mask], min_x=lo_x,
        maximum_micro=line.value(hi_x, 0) + amounts[hi_mask], max_x=hi_x,
    )
    return intervals, switches, envelope
