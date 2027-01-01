"""Перенос опубликованных долей R133 на заданную сумму назначений"""

from decimal import localcontext
from fractions import Fraction
from math import ceil, floor
import re

from r182 import feed


_PARTS = ("C", "P", "U", "Z", "R")
_PP = Fraction(feed.PP)
_FEE = Fraction(feed.FEE)
_CENT = Fraction(feed.CENT)
_HUNDRED = 100
_HALF = Fraction(1, 2)


def _amount(budget):
    if not isinstance(budget, str) or re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", budget) is None:
        raise ValueError("Введите положительную сумму USD с точностью до цента")
    amount = Fraction(budget)
    if amount <= 0:
        raise ValueError("Сумма должна быть положительной")
    return amount


def _usd(cents):
    dollars, change = divmod(abs(cents), _HUNDRED)
    sign = "-" if cents < 0 else ""
    return f"{sign}{dollars}.{change:02}"


def _rounded_cents(amount):
    cents = amount * _HUNDRED
    return floor(cents + _HALF) if cents >= 0 else ceil(cents - _HALF)


def _pct_bounds(value):
    return max(0, value - _PP), min(_HUNDRED, value + _PP)


def _outward_usd(amounts, percentages):
    # Множитель 100 центов за USD сокращается с делением процента на 100
    cents = [amount * pct for amount in amounts for pct in percentages]
    return {"low": _usd(floor(min(cents))), "high": _usd(ceil(max(cents)))}


def _published_parts(b):
    if set(b.parts) != set(_PARTS):
        raise ValueError("Неизвестный состав назначений")
    with localcontext() as context:
        context.prec = 50
        feed.check(b)
    counts = b.scopes["ALL"].counts
    support = {
        "C": counts["transferred"],
        "P": counts["missing"],
        "U": counts["transfer_unknown"] + counts["censored"],
        "Z": counts["zero"],
        "R": counts["positive"],
    }
    points = {}
    bounds = {}
    for key in _PARTS:
        point = Fraction(b.parts[key])
        low, high = _pct_bounds(point)
        if support[key] == 0:
            if low > 0:
                raise ValueError("Положительная статья при нулевом счетчике")
            point = low = high = 0
        points[key] = point
        bounds[key] = low, high
    lower_total = sum(low for low, _ in bounds.values())
    upper_total = sum(high for _, high in bounds.values())
    if not lower_total <= _HUNDRED <= upper_total:
        raise ValueError("Несовместимый баланс пяти статей")
    return points, bounds, support


def _state(point, shown, count):
    if count == 0:
        return "ZERO_COUNT"
    if point == 0:
        return "SOURCE_ZERO_POSITIVE_POSSIBLE"
    if shown == 0:
        return "BELOW_DISPLAY_CENT"
    return "APPROXIMATE"


def _fee(b, points, bounds):
    rate = (points["C"] + points["U"]) * _FEE
    low, high = ((c + u) * _FEE for c, u in zip(bounds["C"], bounds["U"], strict=True))
    recorded = Fraction(b.scopes["ALL"].pct["commission_of_all_target_budget"])
    rec_low, rec_high = _pct_bounds(recorded)
    if max(low, rec_low) > min(high, rec_high):
        raise ValueError("Комиссия расходится с опубликованным номиналом")
    return rate, (low, high)


def _price_gap(budget, budget_bounds, points, bounds):
    loss_pct = points["Z"] + points["R"]
    low = bounds["P"][0] - bounds["Z"][1] - bounds["R"][1]
    high = bounds["P"][1] - bounds["Z"][0] - bounds["R"][0]
    status = "UNKNOWN"
    if low > 0:
        status = "ABOVE"
    elif high <= 0:
        status = "AT_OR_BELOW"
    return {
        "rounding_and_zero_usd": _usd(_rounded_cents(budget * loss_pct / _HUNDRED)),
        "gap_usd": _usd(_rounded_cents(budget * (points["P"] - loss_pct) / _HUNDRED)),
        "gap_bounds_usd": _outward_usd(budget_bounds, (low, high)),
        "status": status,
    }


def _scale(b, budget, budget_tolerance):
    points, bounds, support = _published_parts(b)
    budget_bounds = max(0, budget - budget_tolerance), budget + budget_tolerance
    shown = {
        key: _rounded_cents(budget * points[key] / _HUNDRED)
        for key in _PARTS
    }
    budget_cents = _rounded_cents(budget)
    fee_pct, fee_bounds = _fee(b, points, bounds)
    return {
        "budget_usd": _usd(budget_cents),
        "parts_usd": {key: _usd(shown[key]) for key in _PARTS},
        "balance_usd": _usd(budget_cents - sum(shown.values())),
        "fee_usd": _usd(_rounded_cents(budget * fee_pct / _HUNDRED)),
        "budget_bounds_usd": _outward_usd(budget_bounds, (_HUNDRED, _HUNDRED)),
        "part_bounds_usd": {key: _outward_usd(budget_bounds, bounds[key]) for key in _PARTS},
        "part_status": {key: _state(points[key], shown[key], support[key]) for key in _PARTS},
        "fee_bounds_usd": _outward_usd(budget_bounds, fee_bounds),
        "price_vs_rounding": _price_gap(budget, budget_bounds, points, bounds),
        "central_values": "APPROXIMATE",
        "cent_rounding": "HALF_UP",
        "pct_tolerance_pp": str(feed.PP),
    }


def scale(b: feed.Book, budget: str) -> dict:
    """Масштабировать назначения, сохранив состав и комиссию отдельно"""
    return _scale(b, _amount(budget), 0)


def study() -> dict:
    books = {}
    for b in feed.cases():
        scope = b.scopes["ALL"]
        books[b.key] = {
            "n": scope.n,
            "fixed_budget": scale(b, "100000.00"),
            "mean_assignment": _scale(b, Fraction(scope.mean["assigned"]), _CENT),
        }
    return {"books": books, "markup_bps": 0, "commission_bps": int(_FEE * 10_000)}
