"""Внешние границы оборота и просадки при фиксированных долях"""

from fractions import Fraction
from math import ceil, floor
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r212 import feed


BASE_FEE = Fraction(feed.G)
BASIS = int(feed.BP)
BASE_BP = int(BASE_FEE * BASIS)
TURN_LIMIT = 25
DD_LIMIT = 5


def _number(value):
    if value is None or value == "":
        return None
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        raise ValueError("STOP неверный формат числа") from None


def _archive(row):
    result = []
    for key, scenario in (row.get("archive") or {}).items():
        drawdown = _number((scenario or {}).get("drawdown"))
        if drawdown is None:
            continue
        feed.require(0 <= drawdown <= 1, "просадка вне долей от 0 до 1")
        if key == "FREE":
            buy = sell = Fraction(0)
        else:
            shift_bp = _number(key)
            feed.require(shift_bp is not None and 0 <= shift_bp < BASIS, "смещение цены")
            shift = shift_bp / BASIS
            buy = BASE_FEE + (1 + BASE_FEE) * shift
            sell = BASE_FEE + (1 - BASE_FEE) * shift
            feed.require(buy < 1 and sell < 1, "затраты стороны сделки")
        result.append((key, buy, sell, drawdown))
    return result


def _drawdown_bounds(archive, fee_bp):
    fee = Fraction(fee_bp, BASIS)
    cheaper = [(drawdown, key) for key, buy, sell, drawdown in archive if max(buy, sell) <= fee]
    dearer = [(drawdown, key) for key, buy, sell, drawdown in archive if min(buy, sell) >= fee]
    low, low_key = max(cheaper, key=lambda anchor: anchor[0], default=(Fraction(0), None))
    high, high_key = min(dearer, key=lambda anchor: anchor[0], default=(Fraction(1), None))
    feed.require(low <= high, "несовместимые границы просадки")
    return (100 * low, 100 * high), {"low": low_key, "high": high_key}


def _turnover_bounds(row, months, fee_bp):
    band = (row.get("bands") or {}).get(str(fee_bp)) or {}
    lower, upper = (_number(band.get(key)) for key in ("turn_lo", "turn_hi"))
    low = Fraction(0) if lower is None else lower
    high = Fraction(2 * months) if upper is None else upper
    feed.require(0 <= low <= high <= 2 * months, "несовместимые границы оборота")

    source = {"low": "bands" if lower is not None else None, "high": "bands" if upper is not None else None}
    if fee_bp == 0:
        free = (row.get("archive") or {}).get("FREE") or {}
        exact, anchor = _number(free.get("turnover")), "FREE"
    elif fee_bp == BASE_BP:
        exact, anchor = _number(row.get("turnover")), "BASE"
    else:
        exact = anchor = None
    if exact is not None:
        feed.require(low <= exact <= high, "известный оборот вне расчетных границ")
        low = high = exact
        source = {"low": anchor, "high": anchor}

    return (1200 * low / months, 1200 * high / months), source


def _difference(left, right):
    return left[0] - right[1], left[1] - right[0]


def _edge(value, places, upper):
    scale = 10 ** places
    part = ceil(value * scale) if upper else floor(value * scale)
    whole, remainder = divmod(abs(part), scale)
    sign = "-" if part < 0 else ""
    return f"{sign}{whole}.{remainder:0{places}d}"


def _interval(bounds):
    low, high = bounds
    return {"low": _edge(low, 12, False), "high": _edge(high, 12, True)}


def _gate(bounds, limit):
    low, high = bounds
    if high <= limit:
        return "PASS"
    if low > limit:
        return "FAIL"
    return "UNKNOWN"


def constraints(c):
    """Проверяет односторонние ограничения S01, левая книга минус правая"""
    left, right = (c.get(side) or {} for side in ("left", "right"))
    months = c.get("months")
    feed.require(months is None or type(months) is int and months > 0, "число месяцев")
    left_archive, right_archive = _archive(left), _archive(right)
    levels = {}
    for rate in feed.RATES:
        dd_left, dd_left_keys = _drawdown_bounds(left_archive, rate)
        dd_right, dd_right_keys = _drawdown_bounds(right_archive, rate)
        dd = _difference(dd_left, dd_right)
        dd_status = _gate(dd, DD_LIMIT)
        dd_reason = None
        if dd_status == "UNKNOWN":
            dd_reason = ("не хватает сравнимых архивных сценариев"
                         if None in (*dd_left_keys.values(), *dd_right_keys.values())
                         else "диапазон пересекает предел 5 п.п.")

        turn = None
        turn_status = "UNKNOWN"
        turn_reason = "не указано число месяцев"
        turn_sources = None
        if months is not None:
            turn_left, turn_left_keys = _turnover_bounds(left, months, rate)
            turn_right, turn_right_keys = _turnover_bounds(right, months, rate)
            turn = _difference(turn_left, turn_right)
            turn_sources = {"left": turn_left_keys, "right": turn_right_keys}
            turn_status = _gate(turn, TURN_LIMIT)
            turn_reason = "диапазон пересекает предел 25 п.п." if turn_status == "UNKNOWN" else None

        levels[str(rate)] = {
            "turnover_pp": _interval(turn) if turn is not None else None,
            "drawdown_pp": _interval(dd),
            "turn_status": turn_status,
            "dd_status": dd_status,
            "turn_reason": turn_reason,
            "dd_reason": dd_reason,
            "turnover_sources": turn_sources,
            "drawdown_sources": {
                "left": {"pct": _interval(dd_left), "archive": dd_left_keys},
                "right": {"pct": _interval(dd_right), "archive": dd_right_keys},
            },
            "var_status": "UNKNOWN",
        }

    reason = None
    if months is None:
        reason = "не указано число месяцев"
    elif not left_archive or not right_archive:
        reason = "не хватает архивной просадки по одной или обеим книгам"
    return {
        "status": "UNKNOWN" if reason else "OK",
        "reason": reason,
        "levels": levels,
        "adaptive_var_status": "UNKNOWN",
    }


def _panel_interval(bounds):
    if bounds is None:
        return "UNKNOWN"
    lower = _edge(Fraction(bounds["low"]), 2, False).replace(".", ",")
    upper = _edge(Fraction(bounds["high"]), 2, True).replace(".", ",")
    return f"от {lower} до {upper}"


def _panel(cases):
    primary = cases["STRICT/H-M"]["levels"]["10"]
    answer = (
        f"При 10 б.п. на 270 месяцах H-M имеет разность оборота {_panel_interval(primary['turnover_pp'])} п.п. "
        f"и просадки {_panel_interval(primary['drawdown_pp'])} п.п."
    )
    rows = []
    for key, case in cases.items():
        level = case["levels"]["10"]
        rows.append([
            key.replace("/", " "), "10", _panel_interval(level["turnover_pp"]), level["turn_status"],
            _panel_interval(level["drawdown_pp"]), level["dd_status"],
        ])
    return {
        "title": "Проходят ли оборот и просадка ограничения S01",
        "answer": answer,
        "columns": ["Окно и пара", "Тариф, б.п.", "Годовой оборот, п.п.", "Лимит 25 п.п.",
                    "Макс. просадка, п.п.", "Лимит 5 п.п."],
        "rows": rows,
        "note": ("Левая книга минус правая. Оборот включает обе стороны каждой сделки и все месяцы. "
                 "Просадка ограничена по архиву, годовой адаптивный VaR остается UNKNOWN. "
                 "FLAT содержит условное продолжение после июня 2019 года"),
    }


def study():
    records = feed.cases()
    by_id = {c["id"]: constraints(c) for c in records}
    ids = [f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS]
    feed.require(len(records) == len(by_id) and by_id.keys() == set(ids), "ключи шести сравнений")
    cases = {key: by_id[key] for key in ids}
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(case["status"] == "OK" for case in cases.values()) else "UNKNOWN",
            "primary": "STRICT/H-M",
            "rate_bp": 10,
            "adaptive_var_status": "UNKNOWN",
            "adaptive_var_reason": "годовой риск адаптивной политики из сводок просадки и оборота неизвестен",
            "at_10": {
                key: {field: case["levels"]["10"][field] for field in ("turn_status", "dd_status")}
                for key, case in cases.items()
            },
        },
        "panel": _panel(cases),
    }
