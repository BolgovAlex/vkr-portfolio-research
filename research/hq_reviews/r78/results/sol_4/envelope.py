"""Точные денежные границы для общих сдвигов архивных цен."""

from collections.abc import Mapping, Sequence
from fractions import Fraction
from itertools import pairwise
from typing import Literal, TypedDict


ZERO = Fraction(0)
Rational = Fraction | int


class PriceKey(TypedDict):
    headroom: Rational
    costs: Mapping[str, Rational]


class Vertex(TypedDict):
    cap: Fraction
    lower: Fraction
    upper: Fraction
    lower_slope_right: Fraction
    upper_slope_right: Fraction


class SignLoss(TypedDict):
    status: str
    first_cap: Fraction | None
    strict_change: bool


class Crossing(SignLoss):
    boundary: Literal["lower", "upper"] | None


class Uniform(SignLoss):
    max_cap: Fraction
    slope: Fraction
    at_max: Fraction
    limiting_key_count: int


class Envelope(TypedDict):
    d0: Fraction
    max_cap: Fraction
    vertices: list[Vertex]
    saturated_lower: Fraction
    saturated_upper: Fraction
    crossing: Crossing
    uniform: Uniform


def _terms(keys: Sequence[PriceKey], x: str, y: str) -> list[tuple[Fraction, Fraction]]:
    result = []
    for key in keys:
        headroom = Fraction(key["headroom"])
        if headroom < 0:
            raise ValueError("Запас до лимита должен быть неотрицательным")
        cost_diff = Fraction(key["costs"][y]) - Fraction(key["costs"][x])
        result.append((headroom, cost_diff))
    return result


def _vertices(terms: Sequence[tuple[Fraction, Fraction]], d0: Fraction) -> list[Vertex]:
    lower_events: dict[Fraction, Fraction] = {}
    upper_events: dict[Fraction, Fraction] = {}
    for headroom, cost_diff in terms:
        if headroom == 0:
            continue
        lower_events[headroom] = lower_events.get(headroom, ZERO) + min(cost_diff, ZERO)
        upper_events[headroom] = upper_events.get(headroom, ZERO) + max(cost_diff, ZERO)

    lower_slope = sum(lower_events.values(), ZERO)
    upper_slope = sum(upper_events.values(), ZERO)
    vertices: list[Vertex] = [{
        "cap": ZERO, "lower": d0, "upper": d0,
        "lower_slope_right": lower_slope, "upper_slope_right": upper_slope,
    }]
    for cap in sorted(lower_events):
        prior = vertices[-1]
        length = cap - prior["cap"]
        lower = prior["lower"] + lower_slope * length
        upper = prior["upper"] + upper_slope * length
        lower_slope -= lower_events[cap]
        upper_slope -= upper_events[cap]
        vertices.append({
            "cap": cap, "lower": lower, "upper": upper,
            "lower_slope_right": lower_slope, "upper_slope_right": upper_slope,
        })
    return vertices


def _sign_loss(d0: Fraction, points: Sequence[tuple[Fraction, Fraction]]) -> SignLoss:
    if d0 == 0:
        return {"status": "NO_INITIAL_SIGN", "first_cap": ZERO, "strict_change": False}

    direction = 1 if d0 > 0 else -1
    final = direction * points[-1][1]
    if final > 0:
        return {"status": "UNREACHABLE", "first_cap": None, "strict_change": False}

    left, right = next((left, right) for left, right in pairwise(points) if direction * right[1] <= 0)
    first_cap = left[0] - left[1] * (right[0] - left[0]) / (right[1] - left[1])
    strict = final < 0
    return {"status": "STRICT_CHANGE_POSSIBLE" if strict else "TOUCH_ONLY",
            "first_cap": first_cap, "strict_change": strict}


def envelope(keys: Sequence[PriceKey], x: str, y: str, d0: Rational) -> Envelope:
    """Вершины границ, первый ноль и сценарий общего сдвига."""
    initial = Fraction(d0)
    terms = _terms(keys, x, y)
    vertices = _vertices(terms, initial)
    last = vertices[-1]

    if initial == 0:
        crossing: Crossing = {"boundary": None, "status": "NO_INITIAL_SIGN",
                              "first_cap": ZERO, "strict_change": False}
    else:
        boundary = "lower" if initial > 0 else "upper"
        points = [(row["cap"], row[boundary]) for row in vertices]
        crossing = {"boundary": boundary, **_sign_loss(initial, points)}

    uniform_cap = min((headroom for headroom, _ in terms), default=ZERO)
    uniform_slope = sum((cost_diff for _, cost_diff in terms), ZERO)
    uniform_at_max = initial + uniform_cap * uniform_slope
    uniform: Uniform = {
        "max_cap": uniform_cap, "slope": uniform_slope, "at_max": uniform_at_max,
        "limiting_key_count": sum(headroom == uniform_cap for headroom, _ in terms),
        **_sign_loss(initial, [(ZERO, initial), (uniform_cap, uniform_at_max)]),
    }
    return {
        "d0": initial, "max_cap": last["cap"], "vertices": vertices,
        "saturated_lower": last["lower"], "saturated_upper": last["upper"],
        "crossing": crossing, "uniform": uniform,
    }


def solve_witness(keys: Sequence[PriceKey], x: str, y: str, cap: Rational,
                  which: Literal["lower", "upper", "uniform"]) -> tuple[Fraction, ...]:
    """Достигающий набор сдвигов в порядке входных ключей."""
    ceiling = Fraction(cap)
    if ceiling < 0:
        raise ValueError("Потолок должен быть неотрицательным")
    terms = _terms(keys, x, y)
    if which == "uniform":
        limit = min((headroom for headroom, _ in terms), default=ZERO)
        if ceiling > limit:
            raise ValueError("Общий сдвиг выходит за первый лимит")
        return tuple(ceiling for _ in terms)
    if which not in ("lower", "upper"):
        raise ValueError("Неизвестный тип границы")
    direction = -1 if which == "lower" else 1
    return tuple(min(ceiling, headroom) if direction * diff > 0 else ZERO for headroom, diff in terms)


def witness_value(keys: Sequence[PriceKey], x: str, y: str, d0: Rational,
                  shifts: Sequence[Rational], cap: Rational | None = None) -> Fraction:
    """Проверяет допустимость набора и вычисляет денежную разность."""
    ceiling = Fraction(cap) if cap is not None else None
    if ceiling is not None and ceiling < 0:
        raise ValueError("Потолок должен быть неотрицательным")
    value = Fraction(d0)
    for (headroom, cost_diff), shift in zip(_terms(keys, x, y), shifts, strict=True):
        shift = Fraction(shift)
        limit = min(headroom, ceiling) if ceiling is not None else headroom
        if not (0 <= shift <= limit):
            raise ValueError("Сдвиг выходит за допустимую границу ключа")
        value += cost_diff * shift
    return value
