"""Вывод денег и сравнение счетов при частичном расчете"""

from decimal import Context, Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r213 import feed


ZERO = Decimal(0)
ONE = Decimal(1)
SIDES = ("left", "right")


def _number(value):
    if value is None or value == "":
        return None
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("STOP неверный формат суммы") from None
    feed.require(result.is_finite(), "конечность суммы")
    return result


def _reference(account):
    nav, cash = (_number(account.get(key)) for key in ("nav3_usd", "cash3_usd"))
    if nav is None or cash is None:
        return None
    feed.require(nav > 0 and 0 <= cash <= nav, "состав конечного капитала")
    return nav, cash


def _rounded(value, places, rounding):
    result = value.quantize(ONE.scaleb(-places), rounding=rounding)
    if result == 0:
        result = result.copy_abs()
    return format(result, "f")


def _interval(pair):
    low, high = pair
    return {"low": _rounded(low, 12, ROUND_FLOOR), "high": _rounded(high, 12, ROUND_CEILING)}


def _scale(pair, numerator, denominator):
    return tuple(value * numerator / denominator for value in pair)


def _net_at_reference(reference, rate, slip):
    nav, cash = reference
    return (nav - cash) * (1 - Decimal(slip) / feed.BP) * (1 - Decimal(rate) / feed.BP)


def _withdrawal(nav_usd, reference, due, percent):
    nav, cash = reference
    need = max(ZERO, nav * percent / 100 - cash)
    after = max(ZERO, need - due)
    fraction = None
    if after == 0:
        fraction = _rounded(need / due if need else ZERO, 18, ROUND_CEILING)
    return {
        "status": "OK" if after == 0 else "IMPOSSIBLE",
        "short_before_usd": _interval(_scale(nav_usd, need, nav)),
        "short_after_usd": _interval(_scale(nav_usd, after, nav)),
        "required_fraction": fraction,
    }


def _closed(c, side, level, reference, rate, slip):
    nav_bounds = level.get(side + "_usd") or {}
    if reference is None or any(nav_bounds.get(key) in (None, "") for key in ("low", "high")):
        return None
    return feed.close(c, side, rate, slip)


def _availability(book, result, reference, due):
    if result is None:
        return {
            "book": book,
            "status": "UNKNOWN",
            "reason": "неизвестны касса или границы капитала",
            "cash_usd": None,
            "due_usd": None,
            "cash_at_half_receipt_usd": None,
            "total_usd": None,
            "withdrawals": {
                str(percent): {"status": "UNKNOWN", "short_before_usd": None,
                               "short_after_usd": None, "required_fraction": None}
                for percent in feed.WITHDRAWALS
            },
        }

    cash_usd, due_usd = (result[key] for key in ("cash_usd", "due_usd"))
    half = tuple(cash + receipt / 2 for cash, receipt in zip(cash_usd, due_usd))
    return {
        "book": book,
        "status": "OK",
        "cash_usd": _interval(cash_usd),
        "due_usd": _interval(due_usd),
        "cash_at_half_receipt_usd": _interval(half),
        "total_usd": _interval(result["after_usd"]),
        "withdrawals": {
            str(percent): _withdrawal(result["nav_usd"], reference, due, percent)
            for percent in feed.WITHDRAWALS
        },
    }


def _nonpositive(start, end):
    if max(start, end) <= 0:
        return ZERO, ONE
    if min(start, end) > 0:
        return None
    crossing = start / (start - end)
    return (crossing, ONE) if start > 0 else (ZERO, crossing)


def _order(bounds):
    low, high = bounds
    if low > 0:
        return "LEFT"
    if high < 0:
        return "RIGHT"
    return "EQUAL" if low == high == 0 else "UNKNOWN"


def _order_switch(closed, references, due):
    if any(closed[side] is None for side in SIDES):
        return {
            "status": "UNKNOWN", "reason": "неизвестны касса или границы капитала",
            "at_zero_usd": None, "at_one_usd": None, "zero_order": "UNKNOWN", "one_order": "UNKNOWN",
            "equal_fraction": None, "threshold_fraction": None,
        }

    left_nav, left_cash = references["left"]
    right_nav, right_cash = references["right"]
    left_values, right_values = (closed[side]["nav_usd"] for side in SIDES)
    # Сравниваем с общим положительным знаменателем для точного учета равенства
    start = feed.delta(
        tuple(value * left_cash * right_nav for value in left_values),
        tuple(value * right_cash * left_nav for value in right_values),
    )
    end = feed.delta(
        tuple(value * (left_cash + due["left"]) * right_nav for value in left_values),
        tuple(value * (right_cash + due["right"]) * left_nav for value in right_values),
    )
    lower_ok = _nonpositive(start[0], end[0])
    upper_ok = _nonpositive(-start[1], -end[1])
    equal = None
    if lower_ok is not None and upper_ok is not None:
        low, high = max(lower_ok[0], upper_ok[0]), min(lower_ok[1], upper_ok[1])
        if low <= high:
            equal = low, high

    zero_order, one_order = _order(start), _order(end)
    reason = None
    if equal is None:
        status = "NO_SWITCH"
    elif zero_order == one_order == "EQUAL":
        status = "TIE"
    elif {zero_order, one_order} == {"LEFT", "RIGHT"}:
        status = "SWITCH"
    elif equal[0] == equal[1] and equal[0] in (ZERO, ONE):
        status = "TOUCH"
    elif left_cash * right_nav == right_cash * left_nav:
        status = "NO_SWITCH"
        reason = "при одинаковой доле кассы порядок каждой реализации постоянен"
    else:
        status = "UNKNOWN"
        reason = "внешние границы допускают разные порядки"

    denominator = left_nav * right_nav
    return {
        "status": status, "reason": reason,
        "at_zero_usd": _interval(_scale(start, ONE, denominator)),
        "at_one_usd": _interval(_scale(end, ONE, denominator)),
        "zero_order": zero_order, "one_order": one_order,
        "equal_fraction": _interval(equal) if equal is not None else None,
        "threshold_fraction": format(equal[0], "f") if equal is not None and equal[0] == equal[1] else None,
    }


def availability(c):
    """Проверяет доступность вывода и порядок при общей доле поступления"""
    with localcontext(Context(prec=120)):
        accounts = {side: c.get(side) or {} for side in SIDES}
        references = {side: _reference(account) for side, account in accounts.items()}
        given = c.get("levels") or {}
        levels, extra = {}, {}
        complete = True
        for rate in feed.RATES:
            by_slip = {}
            rate_level = given.get(str(rate)) or {}
            for slip in feed.SLIPS:
                closed, due = {}, {}
                by_slip[str(slip)] = level = {}
                for side in SIDES:
                    reference = references[side]
                    sale = _closed(c, side, rate_level, reference, rate, slip)
                    closed[side] = sale
                    receipt = _net_at_reference(reference, rate, slip) if sale is not None else None
                    due[side] = receipt
                    level[side] = _availability(accounts[side].get("book"), sale, reference, receipt)
                    complete = complete and sale is not None
                if slip == 0:
                    extra[str(rate)] = _order_switch(closed, references, due)
            levels[str(rate)] = by_slip

        return {
            "status": "OK" if complete else "UNKNOWN",
            "reason": None if complete else "нет части исходных денежных оценок",
            "settlement_date": None,
            "settlement_timing_status": "UNKNOWN",
            "levels": levels,
            "extra": extra,
        }


def _usd(bounds):
    if bounds is None:
        return "UNKNOWN"
    low = Decimal(_rounded(Decimal(bounds["low"]), 2, ROUND_FLOOR))
    high = Decimal(_rounded(Decimal(bounds["high"]), 2, ROUND_CEILING))
    return f"от {low:,.2f} до {high:,.2f}".translate(str.maketrans(".,", ", "))


def _percent(withdrawal):
    if withdrawal["status"] == "IMPOSSIBLE":
        return "Недостижимо"
    value = withdrawal["required_fraction"]
    return "UNKNOWN" if value is None else _rounded(Decimal(value) * 100, 2, ROUND_CEILING).replace(".", ",")


def _panel(cases):
    accounts = {}
    for key, case in cases.items():
        window, pair = key.split("/")
        level = case["levels"]["10"]["0"]
        for side, book in zip(SIDES, pair.split("-")):
            accounts.setdefault((window, book), level[side])

    main = cases["STRICT/H-M"]["levels"]["10"]["0"]
    targets = [main[side]["withdrawals"]["80"] for side in SIDES]
    h, m = map(_percent, targets)
    if all(target["status"] == "OK" for target in targets):
        required = f"по {h}%" if h == m else f"{h}% и {m}% соответственно"
        answer = (f"На 270 месяцах при 10 б.п. для вывода 80% оценки H и M достаточно "
                  f"получить {required} чистой выручки")
    else:
        answer = f"Вывод 80% оценки при 10 б.п. на 270 месяцах - H {h}, M {m}"
    return {
        "title": "Сколько денег можно вывести после продажи",
        "answer": answer,
        "columns": ["Окно и счет", "Касса до зачисления, USD", "При половине выручки, USD",
                    "При полной выручке, USD", "Нужно выручки для 80% V, %"],
        "rows": [
            [f"{window} {book}", _usd(row["cash_usd"]), _usd(row["cash_at_half_receipt_usd"]),
             _usd(row["total_usd"]), _percent(row["withdrawals"]["80"])]
            for (window, book), row in accounts.items()
        ],
        "note": ("Продажа по отметке с комиссией 10 б.п. Цель в долях оценки перед продажей при этом тарифе. "
                 "В последнем столбце доля чистой выручки округлена вверх. Даты фактических поступлений неизвестны. "
                 "FLAT содержит условное продолжение после июня 2019 года"),
    }


def study():
    records = feed.cases()
    by_id = {c["id"]: availability(c) for c in records}
    ids = [f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS]
    feed.require(len(records) == len(by_id) and by_id.keys() == set(ids), "ключи шести сравнений")
    cases = {key: by_id[key] for key in ids}
    primary = cases["STRICT/H-M"]["levels"]["10"]["0"]
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(case["status"] == "OK" for case in cases.values()) else "UNKNOWN",
            "primary": "STRICT/H-M",
            "rate_bp": 10,
            "slip_bp": 0,
            "withdrawal_pct": 80,
            "required_fraction": {side: primary[side]["withdrawals"]["80"]["required_fraction"] for side in SIDES},
            "order_at_10": {key: case["extra"]["10"]["status"] for key, case in cases.items()},
            "flat_bh_equal_fraction": cases["FLAT/B-H"]["extra"]["10"]["equal_fraction"],
            "settlement_timing_status": "UNKNOWN",
        },
        "panel": _panel(cases),
    }
