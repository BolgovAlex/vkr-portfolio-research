"""Денежные границы для фиксированных долей и готовых сводок R212."""

import sys
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r212 import feed


CENT = Decimal("0.01")
ARCHIVE_KEYS = {0: "FREE", 3: "0"}


def _amount(value, *, positive=False):
    if value is None or value == "":
        return None
    feed.require(isinstance(value, (str, Decimal)) or type(value) is int, "формат суммы")
    number = Decimal(value)
    feed.require(
        number.is_finite() and (number > 0 if positive else number >= 0),
        "область величины",
    )
    return number


def _number(value):
    if value is None:
        return None
    whole, dot, fractional = format(value, "f").partition(".")
    fractional = fractional.rstrip("0")
    return f"{whole}.{fractional.ljust(9, '0')}" if dot and fractional else whole


def _difference(left, right):
    if left is None or right is None:
        return None
    return left - right


def _bounds(data, stem):
    data = data or {}
    low = _amount(data.get(f"{stem}_lo"), positive=stem == "nav")
    high = _amount(data.get(f"{stem}_hi"), positive=stem == "nav")
    feed.require(low is None or high is None or low <= high, "порядок границ")
    return low, high


def _interval(low, high):
    return {"low": _number(low), "high": _number(high)}


def _contains(bounds, value):
    low, high = bounds
    return value is None or ((low is None or value >= low) and (high is None or value <= high))


def _reference(account, rate, bounds):
    record = (account.get("archive") or {}).get(ARCHIVE_KEYS[rate])
    if not record:
        return None
    feed.require(record["fee_bp"] == rate and record["slip_bp"] == 0, "тариф ориентира")
    nav = _amount(record.get("nav"), positive=True)
    feed.require(_contains(bounds, nav), "ориентир вне границ капитала")
    return nav


def _level(left, right, rate, left_base, right_base):
    left_band = (left.get("bands") or {}).get(str(rate))
    right_band = (right.get("bands") or {}).get(str(rate))
    left_nav = _bounds(left_band, "nav")
    right_nav = _bounds(right_band, "nav")
    left_turn = _bounds(left_band, "turn")
    right_turn = _bounds(right_band, "turn")
    left_lo, left_hi = left_nav
    right_lo, right_hi = right_nav
    low = _difference(left_lo, right_hi)
    high = _difference(left_hi, right_lo)
    base_delta = _difference(left_base, right_base)
    result = {
        "status": "OK",
        "left_nav": _interval(*left_nav),
        "right_nav": _interval(*right_nav),
        "delta_usd": _interval(low, high),
        "change_usd": _interval(_difference(low, base_delta), _difference(high, base_delta)),
        "left_loss_usd": _interval(_difference(left_base, left_hi), _difference(left_base, left_lo)),
        "right_loss_usd": _interval(
            _difference(right_base, right_hi), _difference(right_base, right_lo)
        ),
        "left_turn": _interval(*left_turn),
        "right_turn": _interval(*right_turn),
    }
    complete = all(value is not None for value in (*left_nav, *right_nav, *left_turn, *right_turn))
    if rate in ARCHIVE_KEYS:
        left_anchor = _reference(left, rate, left_nav)
        right_anchor = _reference(right, rate, right_nav)
        result["archive"] = {
            "key": ARCHIVE_KEYS[rate],
            "left_nav": _number(left_anchor),
            "right_nav": _number(right_anchor),
            "delta_usd": _number(_difference(left_anchor, right_anchor)),
        }
        complete = complete and left_anchor is not None and right_anchor is not None
    if rate == 3:
        feed.require(_contains(left_nav, left_base), "исходный левый капитал вне границ")
        feed.require(_contains(right_nav, right_base), "исходный правый капитал вне границ")
    if not complete or base_delta is None:
        result.update(status="UNKNOWN", reason="не хватает границ, капитала или ориентира")
    return result


def capital(c):
    """Получить денежные интервалы в USD и отдельные ориентиры из архива."""
    left, right = c["left"], c["right"]
    period, pair = c["period"], c["pair"]
    feed.require(
        feed.PERIODS.get(period) == (c["months"], c["end"], c["ready"])
        and pair in feed.PAIRS
        and pair == f'{left["book"]}-{right["book"]}'
        and c["id"] == f"{period}/{pair}",
        "период или пара",
    )
    with localcontext() as ctx:
        ctx.prec = 80
        left_base = _amount(left.get("nav"), positive=True)
        right_base = _amount(right.get("nav"), positive=True)
        left_paid = _amount(left.get("fees"))
        right_paid = _amount(right.get("fees"))
        levels = {
            str(rate): _level(left, right, rate, left_base, right_base) for rate in feed.RATES
        }
        free = levels["0"]["archive"]
        left_drag = _difference(_amount(free["left_nav"]), left_base)
        right_drag = _difference(_amount(free["right_nav"]), right_base)
        result = {
            "status": "OK",
            "left": left["book"],
            "right": right["book"],
            "period": period,
            "months": c["months"],
            "end": c["end"],
            "baseline": {
                "fee_bp": 3,
                "left_nav": _number(left_base),
                "right_nav": _number(right_base),
                "delta_usd": _number(_difference(left_base, right_base)),
                "left_paid_usd": _number(left_paid),
                "right_paid_usd": _number(right_paid),
                "paid_delta_usd": _number(_difference(left_paid, right_paid)),
                "left_drag_usd": _number(left_drag),
                "right_drag_usd": _number(right_drag),
                "drag_delta_usd": _number(_difference(left_drag, right_drag)),
            },
            "levels": levels,
        }
    if left_paid is None or right_paid is None or any(
        level["status"] != "OK" for level in levels.values()
    ):
        result.update(status="UNKNOWN", reason="неполные сводки для части денежных сравнений")
    return result


def _money_band(interval):
    if None in interval.values():
        return "UNKNOWN"
    with localcontext() as ctx:
        ctx.prec = 80
        low = Decimal(interval["low"]).quantize(CENT, rounding=ROUND_FLOOR)
        high = Decimal(interval["high"]).quantize(CENT, rounding=ROUND_CEILING)
    return f"от {low:,.2f} до {high:,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases):
    primary = cases["STRICT/H-M"]["levels"]["10"]["delta_usd"]
    amount = _money_band(primary)
    if amount == "UNKNOWN":
        answer = "Разница H минус M при 10 б.п. на 270 месяцах STRICT - UNKNOWN"
    elif Decimal(primary["low"]) > 0:
        answer = f"На 270 месяцах STRICT при 10 б.п. преимущество H над M составляет {amount} USD"
    else:
        answer = f"Разница H минус M при 10 б.п. на 270 месяцах STRICT, USD - {amount}"

    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            case = cases[f"{period}/{pair}"]
            level = case["levels"]["10"]
            rows.append([
                f'{period}, {case["months"]} мес., {pair}',
                _money_band(level["left_nav"]),
                _money_band(level["right_nav"]),
                _money_band(level["delta_usd"]),
                _money_band(level["change_usd"]),
            ])
    return {
        "title": "Конечный капитал при комиссии 10 б.п. на сторону",
        "answer": answer,
        "columns": [
            "Окно и пара", "Левый NAV, USD", "Правый NAV, USD",
            "Разница NAV, USD", "Изменение разницы с 3 б.п., USD",
        ],
        "rows": rows,
        "note": (
            "Начальный капитал каждой книги 100 000 USD. Включены все месяцы, доли после затрат "
            "сохранены. FLAT включает условные нулевые изменения при пропусках. Пределы внешние. "
            "Суммы списаний и статистические интервалы оцениваются отдельно"
        ),
    }


def _fee_example():
    opening, growth, fee = 100, 2, 3
    free = opening * growth
    early = (opening - fee) * growth
    late = free - fee
    return {
        "opening_usd": opening,
        "valuation_factor": growth,
        "fee_paid_each_usd": fee,
        "free_end_usd": free,
        "early_end_usd": early,
        "late_end_usd": late,
        "early_drag_usd": free - early,
        "late_drag_usd": free - late,
    }


def study():
    cases = {}
    for case in feed.cases():
        key = case["id"]
        feed.require(key not in cases, "повтор случая")
        cases[key] = capital(case)
    feed.require(
        cases.keys() == {f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS},
        "неполный календарь пар",
    )
    primary = cases["STRICT/H-M"]["levels"]["10"]
    return {
        "cases": cases,
        "summary": {
            "primary": {
                "case": "STRICT/H-M",
                "fee_bp": 10,
                "status": primary["status"],
                "delta_usd": primary["delta_usd"],
                "change_usd": primary["change_usd"],
                "left_loss_usd": primary["left_loss_usd"],
                "right_loss_usd": primary["right_loss_usd"],
            },
            "fee_timing_example": _fee_example(),
        },
        "panel": _panel(cases),
    }
