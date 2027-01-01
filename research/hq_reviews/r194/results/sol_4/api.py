"""Общий конец, равные веса стартов и точная граница переноса веса R133"""

from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from itertools import groupby

from r194 import feed


ZERO = Fraction(0)
YEAR_END = 22
JUNE_END = 23


def _text(value):
    if value is None:
        return None
    d = Decimal(value.numerator) / Decimal(value.denominator)
    return format(d, "f") if d.as_tuple().exponent <= -12 else f"{d:.12f}"


def _exact(value):
    return {
        "numerator": f"{value.numerator}.000000000000",
        "denominator": f"{value.denominator}.000000000000",
    }


def _weighted(weights, values):
    return sum((w * x for w, x in zip(weights, values, strict=True)), ZERO)


def _distance(before, after):
    return sum((abs(a - b) for a, b in zip(before, after, strict=True)), ZERO) / 2


def _tie_shift(differences):
    """Перенести вес с крайних доноров к одной дате с наибольшим встречным вкладом"""
    uniform = Fraction(1, len(differences))
    mean = sum(differences, ZERO) * uniform
    weights = [uniform] * len(differences)
    if mean == 0:
        return mean, weights, None, [], False, "ALREADY_TIED"

    oriented = [d if mean > 0 else -d for d in differences]
    receiver = min(range(len(oriented)), key=oriented.__getitem__)
    floor = oriented[receiver]
    if floor > 0:
        return mean, None, None, [], False, "TIE_IMPOSSIBLE"

    need = abs(mean)
    transfers = []
    for i in sorted(range(len(oriented)), key=lambda k: (-oriented[k], k)):
        if need == 0:
            break
        benefit = oriented[i] - floor
        if benefit == 0:
            break
        sent = min(uniform, need / benefit)
        weights[i] -= sent
        weights[receiver] += sent
        need -= sent * benefit
        transfers.append((i, sent))
    if need or sum(weights, ZERO) != 1 or min(weights) < 0 or _weighted(weights, differences) != 0:
        raise ValueError("STOP")

    reversible = floor < 0
    return mean, weights, receiver, transfers, reversible, "REVERSIBLE" if reversible else "TIE_ONLY"


def _calendar(left, right):
    if len(left) != JUNE_END + 1 or len(right) != len(left):
        raise ValueError("STOP")
    previous = ""
    previous_months = previous_ready = 0
    for i, (l, r) in enumerate(zip(left, right, strict=True)):
        if (
            (l.date, l.months, l.ready) != (r.date, r.months, r.ready)
            or date.fromisoformat(l.date).isoformat() != l.date
            or l.date <= previous
            or l.months != (12 * i if i <= YEAR_END else 270)
            or not 0 <= l.ready - previous_ready <= l.months - previous_months
            or not isinstance(l.nav, Fraction)
            or not isinstance(r.nav, Fraction)
            or min(l.nav, r.nav) <= 0
        ):
            raise ValueError("STOP")
        previous, previous_months, previous_ready = l.date, l.months, l.ready


def _witness(transfers, receiver, uniform):
    full = [i for i, amount in transfers if amount == uniform]
    partial = next(((i, amount) for i, amount in transfers if amount < uniform), None)
    return {
        "receiver": receiver,
        "full_donors": full,
        "partial_donor": (
            {"i": partial[0], "weight_removed": _text(partial[1]), "exact_weight_removed": _exact(partial[1])}
            if partial is not None else None
        ),
    }


def _plateaus(left, right, differences, uniform, weights):
    runs = []
    for _, group in groupby(range(len(differences)), key=lambda i: (left[i].nav, right[i].nav, left[i].ready)):
        steps = list(group)
        if len(steps) < 2:
            continue
        mass_before = len(steps) * uniform
        mass_after = None if weights is None else sum((weights[i] for i in steps), ZERO)
        diff = differences[steps[0]]
        runs.append({
            "i": steps,
            "first_start": left[steps[0]].date,
            "last_start": left[steps[-1]].date,
            "weight_before": _text(mass_before),
            "weight_after": _text(mass_after),
            "gap_per_start": _text(diff),
            "gap_contribution_before": _text(mass_before * diff),
            "gap_contribution_after": _text(mass_after * diff if mass_after is not None else None),
        })
    return runs


def _focus(left, right, grows, differences, weights, receiver, reversible):
    uniform = Fraction(1, len(grows))
    example = None
    if reversible:
        epsilon = Fraction(1, 100)
        changed = [(1 - epsilon) * w + (epsilon if i == receiver else ZERO) for i, w in enumerate(weights)]
        example = {
            "receiver": receiver,
            "mix_to_receiver": _text(epsilon),
            "moved": _text(_distance([uniform] * len(grows), changed)),
            "gap": _text(_weighted(changed, differences)),
        }
    return {
        "uniform_weight": _text(uniform),
        "starts": [
            {
                "i": i,
                "date": left[i].date,
                "left_growth": _text(l),
                "right_growth": _text(r),
                "ratio": _text(l / r),
                "difference": _text(differences[i]),
                "weight_at_tie": None if weights is None else _text(weights[i]),
            }
            for i, (l, r) in enumerate(grows)
        ],
        "plateaus": _plateaus(left, right, differences, uniform, weights),
        "strict_reversal_example": example,
    }


def timing(left, right):
    """Сравнить опубликованные индексы роста от всех начал к каждому общему концу"""
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 60, ROUND_HALF_EVEN
        try:
            _calendar(left, right)
            return _timing(left, right)
        except (AttributeError, IndexError, TypeError, ValueError):
            raise ValueError("STOP") from None


def _timing(left, right):
    ends = {}
    grows = {j: [] for j in range(1, JUNE_END + 1)}
    for i, j in feed.windows():
        grows[j].append((feed.growth(left, i, j), feed.growth(right, i, j)))

    for j, factors in grows.items():
        differences = [a - b for a, b in factors]
        ratios = [a / b for a, b in factors]
        mean, weights, receiver, transfers, reversible, kind = _tie_shift(differences)
        uniform = Fraction(1, j)
        moved = sum((amount for _, amount in transfers), ZERO) if weights is not None else None
        low = min(range(j), key=differences.__getitem__)
        high = max(range(j), key=differences.__getitem__)
        low_ratio = min(range(j), key=ratios.__getitem__)
        entry = {
            "n": j,
            "end": left[j].date,
            "single": _text(differences[0]),
            "equal": _text(mean),
            "lowest": _text(differences[low]),
            "highest": _text(differences[high]),
            "lowest_i": low,
            "highest_i": high,
            "single_ratio": _text(ratios[0]),
            "equal_ratio": _text(sum(a for a, _ in factors) / sum(b for _, b in factors)),
            "lowest_ratio": _text(ratios[low_ratio]),
            "lowest_ratio_i": low_ratio,
            "ratios_by_start": [_text(q) for q in ratios],
            "strict_sign_change_from_single": differences[0] * mean < 0,
            "moved": _text(moved),
            "moved_exact": _exact(moved) if moved is not None else None,
            "reverse_possible": reversible,
            "tie_case": kind,
            "tie_witness": _witness(transfers, receiver, uniform) if weights is not None else None,
        }
        if j in (YEAR_END, JUNE_END):
            entry["focus"] = _focus(left, right, factors, differences, weights, receiver, reversible)
        ends[str(j)] = entry

    years = [ends[str(j)] for j in range(1, YEAR_END + 1)]
    return {
        "status": "PASS",
        "ends": ends,
        "full_year_ends": {
            "n": YEAR_END,
            "strict_sign_changes_single_vs_equal": sum(
                row["strict_sign_change_from_single"] for row in years
            ),
            "tie_reachable": sum(row["moved"] is not None for row in years),
            "strict_reversal_reachable": sum(row["reverse_possible"] for row in years),
        },
    }


def study():
    """Взять шесть пар на одном опубликованном наборе оценок"""
    books = feed.books()
    return {pair: timing(*(books[name] for name in pair.split("-"))) for pair in feed.PAIRS}
