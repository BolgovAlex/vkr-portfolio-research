"""Разложение разностей капитала по опубликованным логарифмам"""

from decimal import Context, Decimal, InvalidOperation, localcontext
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r215 import feed


USD_TOLERANCE = Decimal("0.00001")
LOG_FIELDS = {
    "total_log_bp": "total_bps",
    "fee_log_bp": "fee_bps",
    "equity_log_bp": "equity_share_bps",
    "selection_log_bp": "selection_bps",
}
USD_FIELDS = {
    "fee_usd": "fee_log_bp",
    "equity_usd": "equity_log_bp",
    "selection_usd": "selection_log_bp",
}
FOCUS_PAIRS = ("B-M", "H-M")


def _number(value):
    if value is None or value == "":
        return None
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("STOP неверный формат числа") from None
    feed.require(result.is_finite(), "конечность числа")
    return result


def _difference(left, right):
    return None if None in (left, right) else left - right


def _sum_known(values):
    values = tuple(values)
    return None if None in values else sum(values, Decimal(0))


def _book(row):
    nav, fees, sell, exits, turnover = (
        _number(row.get(key)) for key in ("nav_usd", "fees_usd", "sell_usd", "exit_usd", "turnover")
    )
    free = (row.get("costs") or {}).get("FREE") or {}
    free_nav = _number(free.get("nav"))
    feed.require(all(x is None or x > 0 for x in (nav, free_nav)), "положительность капитала")
    feed.require(all(x is None or x >= 0 for x in (fees, sell, exits, turnover)), "суммы затрат и оборота")
    if None not in (exits, sell):
        feed.require(exits <= sell, "выходы должны входить в продажи")
    exit_share = exits / sell if exits is not None and sell else None
    free_loss = _difference(free_nav, nav)
    feed.require(free_loss is None or free_loss >= -USD_TOLERANCE, "капитал в FREE ниже базового")

    reason = None
    if None in (nav, fees, sell, exits, free_nav, turnover):
        reason = "не хватает оценки счета, платежей, продаж или ориентира FREE"
    elif sell == 0:
        reason = "доля выходов неизвестна при нулевых продажах"

    return {
        "status": "UNKNOWN" if reason else "OK",
        "reason": reason,
        "nav_usd": nav,
        "fees_usd": fees,
        "sell_usd": sell,
        "exit_usd": exits,
        "exit_share_of_sell": exit_share,
        "turnover": turnover,
        "free_nav_usd": free_nav,
        "free_loss_usd": free_loss,
    }


def _components(c):
    sources = c.get("direct") or {}
    values = {}
    for pair in feed.DIRECT:
        row = (sources.get(pair) or {}).get("components") or {}
        values[pair] = {field: _number(row.get(source)) for field, source in LOG_FIELDS.items()}
    return values


def _pair(books, direct, pair, months):
    left, right = (books[k] for k in pair.split("-"))
    route = feed.ROUTES[pair]
    logs = {
        field: _sum_known(sign * direct[leg][field] if direct[leg][field] is not None else None
                          for leg, sign in route.items())
        for field in LOG_FIELDS
    }

    a, b = left["nav_usd"], right["nav_usd"]
    scale = delta = capital_log = None
    if None not in (a, b):
        point = feed.relative(a, b, months)
        delta, capital_log = point["delta_usd"], point["total_log_bp"]
        scale = a if a == b else delta * feed.BP / capital_log

    dollars = {}
    for field, source in USD_FIELDS.items():
        value = logs[source]
        dollars[field] = value * scale / feed.BP if None not in (value, scale) else None
    residual = _difference(delta, _sum_known(dollars.values()))
    if residual is not None:
        feed.require(abs(residual) <= USD_TOLERANCE, "вклады не сходятся с разностью капиталов")

    total_log = logs["total_log_bp"]
    log_residual = _difference(capital_log, total_log)
    if None not in (log_residual, scale):
        feed.require(abs(log_residual * scale / feed.BP) <= USD_TOLERANCE, "логарифм маршрута не сходится с капиталом")

    paid = _difference(left["fees_usd"], right["fees_usd"])
    free_loss = _difference(left["free_loss_usd"], right["free_loss_usd"])
    turnover = _difference(left["turnover"], right["turnover"])
    complete = None not in (scale, paid, free_loss, turnover, *logs.values())
    direct_known = pair in feed.DIRECT and None not in logs.values()
    direct_reason = None
    if not direct_known:
        direct_reason = ("пара рассчитана по заданному маршруту" if pair not in feed.DIRECT
                         else "недостает опубликованных компонентов")

    return {
        "status": "OK" if complete else "UNKNOWN",
        "reason": None if complete else "не хватает исходного капитала, компонента, затрат или оборота",
        "route": route.copy(),
        "direct_components_status": "OK" if direct_known else "UNKNOWN",
        "direct_components_reason": direct_reason,
        **logs,
        **dollars,
        "delta_usd": delta,
        "logmean_usd": scale,
        "log_residual_bp": log_residual,
        "usd_residual": residual,
        "paid_delta_usd": paid,
        "free_loss_delta_usd": free_loss,
        "turn_pp": None if turnover is None else turnover * 1200 / months,
    }


def _exceeds_shortfall(selection, delta):
    return None if None in (selection, delta) else selection < delta < 0


def _via_h(pairs):
    combined = pairs["B-M"]
    route = feed.ROUTES["B-M"]
    totals = {
        field: _sum_known(sign * pairs[leg][field] if pairs[leg][field] is not None else None
                          for leg, sign in route.items())
        for field in USD_FIELDS
    }
    delta = combined["delta_usd"]
    residual = _difference(delta, _sum_known(totals.values()))
    if residual is not None:
        feed.require(abs(residual) <= USD_TOLERANCE, "долларовые вклады через H не сходятся")
    return {
        "status": "UNKNOWN" if residual is None else "OK",
        "reason": "не хватает разложения одного из звеньев" if residual is None else None,
        "own_scales_usd": totals,
        "pair_scale_minus_own_scales_usd": {field: _difference(combined[field], value)
                                           for field, value in totals.items()},
        "usd_residual": residual,
        "selection_exceeds_shortfall": {
            "pair_scale": _exceeds_shortfall(combined["selection_usd"], delta),
            "own_scales": _exceeds_shortfall(totals["selection_usd"], delta),
        },
    }


def _json(value):
    if isinstance(value, Decimal):
        return format(value or Decimal(0), "f")
    if isinstance(value, dict):
        return {key: _json(child) for key, child in value.items()}
    return value


def bridge(c):
    """Переносит опубликованные логарифмические компоненты в USD"""
    with localcontext(Context(prec=65)):
        months = c.get("months")
        feed.require(type(months) is int and months > 0, "горизонт")
        source = c.get("books") or {}
        books = {name: _book(source.get(name) or {}) for name in feed.BOOKS}
        direct = _components(c)
        pairs = {pair: _pair(books, direct, pair, months) for pair in feed.PAIRS}
        pairs["B-M"]["via_h"] = _via_h(pairs)
        complete = all(row["status"] == "OK" for row in (*books.values(), *pairs.values()))
        return _json({
            "status": "OK" if complete else "UNKNOWN",
            "reason": None if complete else "часть входов или показателей неизвестна",
            "books": books,
            "pairs": pairs,
        })


def _display(value):
    return "UNKNOWN" if value is None else format(Decimal(value), "+,.2f").replace(",", " ").replace(".", ",")


def _panel(cases):
    primary = cases["STRICT"]["pairs"]["B-M"]
    answer = (f"За 270 месяцев разность B-M составила {_display(primary['delta_usd'])} USD, "
              f"вклад состава через H {_display(primary['selection_usd'])} USD")
    rows = []
    fields = ("delta_usd", "selection_usd", "equity_usd", "fee_usd", "paid_delta_usd")
    for period, case in cases.items():
        pairs = feed.PAIRS if period == "STRICT" else FOCUS_PAIRS
        for pair in pairs:
            row = case["pairs"][pair]
            rows.append([f"{period} {pair}", *(_display(row[field]) for field in fields)])
    return {
        "title": "Из чего складывается разность конечного капитала",
        "answer": answer,
        "columns": ["Окно и пара", "Разность, USD", "Состав, USD", "Доля акций, USD",
                    "Вклад комиссий, USD", "Разность платежей, USD"],
        "rows": rows,
        "note": ("Левая книга минус правая. Вклад роста переведен по логарифмическому среднему конечных капиталов. "
                 "Для B-M исходные компоненты соединены через H. FLAT содержит условное продолжение после июня 2019 года"),
    }


def study():
    records = feed.cases()
    by_id = {c["id"]: bridge(c) for c in records}
    feed.require(len(records) == len(by_id) and by_id.keys() == set(feed.PERIODS), "ключи двух горизонтов")
    cases = {period: by_id[period] for period in feed.PERIODS}
    fields = ("delta_usd", "total_log_bp", "selection_usd", "equity_usd", "fee_usd",
              "paid_delta_usd", "free_loss_delta_usd")
    focus = {
        period: {pair: {key: case["pairs"][pair][key] for key in fields} for pair in FOCUS_PAIRS}
        for period, case in cases.items()
    }
    window_change = {
        pair: _json(_difference(_number(focus["FLAT"][pair]["delta_usd"]),
                                _number(focus["STRICT"][pair]["delta_usd"])))
        for pair in FOCUS_PAIRS
    }
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(case["status"] == "OK" for case in cases.values()) else "UNKNOWN",
            "focus": focus,
            "flat_minus_strict_delta_usd": window_change,
            "bm_selection_exceeds_shortfall": {
                period: case["pairs"]["B-M"]["via_h"]["selection_exceeds_shortfall"]
                for period, case in cases.items()
            },
            "bm_direct_components_status": "UNKNOWN",
            "bm_route": feed.ROUTES["B-M"].copy(),
        },
        "panel": _panel(cases),
    }
