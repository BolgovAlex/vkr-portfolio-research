"""Достижимые интервалы разности конечных стоимостей при наценке покупки"""

from fractions import Fraction

from r172 import feed


_SHIFTS = (1, 10, 100)
_FIELDS = ("strict_shared", "strict_independent", "restored", "flipped_shared", "funded")


def _exposure(pair):
    left, right = pair["v"]
    amount = pair["amount"]
    if (
        any(x < 0 for side in (left, right) for x in side)
        or sum(left, feed.ZERO) != amount
        or sum(right, feed.ZERO) != amount
        or pair["fee"] != feed.F * amount
        or pair["cash"] != feed.ONE - (1 + feed.F) * amount
    ):
        raise ValueError("Невязка сравниваемых покупок")
    common = sum((abs(a - b) for a, b in zip(left, right, strict=True)), feed.ZERO) / 2
    return amount, common


def _bounds(diff, amount, common, bp):
    price_cost = (1 + feed.F) * Fraction(bp, 10000)
    shared_radius = price_cost * common
    surcharge = price_cost * amount
    shared = (diff - shared_radius, diff + shared_radius)
    independent = (diff - surcharge, diff + surcharge)
    if not independent[0] <= shared[0] <= diff <= shared[1] <= independent[1]:
        raise ValueError("Интервалы ценового сдвига")
    return shared, independent, surcharge


def _strict(diff, interval):
    return (diff > 0 and interval[0] > 0) or (diff < 0 and interval[1] < 0)


def prices(rows):
    """Сводные счетчики по парам и уровням неблагоприятного сдвига"""
    rows = tuple(rows)
    result = {
        key: {
            **feed.counts(rows, key),
            "slip": {str(bp): dict.fromkeys(_FIELDS, 0) for bp in _SHIFTS},
        }
        for key in feed.PAIRS
    }
    for row in rows:
        if not row["ready"]:
            continue
        for key, summary in result.items():
            pair = row["pairs"][key]
            amount, common = _exposure(pair)
            left, right = pair["g"]
            diff = left - right
            for bp in _SHIFTS:
                shared, independent, surcharge = _bounds(diff, amount, common, bp)
                if min(left, right) <= surcharge:
                    raise ValueError("Неположительная стоимость после сдвига")
                shared_ok = _strict(diff, shared)
                independent_ok = _strict(diff, independent)
                flipped = (diff > 0 and shared[0] < 0) or (diff < 0 and shared[1] > 0)
                cell = summary["slip"][str(bp)]
                cell["strict_shared"] += shared_ok
                cell["strict_independent"] += independent_ok
                cell["restored"] += shared_ok and not independent_ok
                cell["flipped_shared"] += flipped
                cell["funded"] += (1 + feed.F) * amount + surcharge <= feed.ONE
    return result
