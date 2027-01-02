from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r211 import feed


UNKNOWN = "UNKNOWN"


def _number(value):
    if value is None or value == "":
        return None
    try:
        decimal = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("STOP число") from None
    feed.require(decimal.is_finite(), "конечное число")
    return Fraction(decimal)


def _decimal(value):
    if value is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 55
        whole, _, digits = format(Decimal(value.numerator) / Decimal(value.denominator), "f").partition(".")
    return whole + "." + digits.rstrip("0").ljust(6, "0")


def _capital(value):
    result = _number(value)
    feed.require(result is None or result > 0, "капитал")
    return result


def _count(value):
    count = _number(value)
    feed.require(count is None or (count.denominator == 1 and count >= 0), "счетчик")
    return None if count is None else int(count)


def _points(years):
    if not years:
        return []
    first = years[0]
    points = [(first["start"], _capital(first["left"]["open"]), _capital(first["right"]["open"]), None)]
    for y in years:
        feed.require(points[-1][0] < y["end"], "порядок дат")
        points.append((y["end"], _capital(y["left"]["close"]), _capital(y["right"]["close"]), _count(y["ready"])))
    return points


def _drawdown_path(points, side):
    peak, maximum, complete = None, Fraction(0), bool(points)
    peak_date = drawdown_peak = trough = None
    curve = []
    for point in points:
        date, capital = point[0], point[side]
        if capital is None:
            complete = False
        if not complete:
            curve.append(None)
            continue
        if peak is None or capital > peak:
            peak, peak_date = capital, date
        dd = (peak - capital) / peak
        curve.append(dd)
        if dd > maximum:
            maximum, drawdown_peak, trough = dd, peak_date, date
    if not complete:
        return curve, (None, None, None)
    return curve, (maximum, drawdown_peak, trough)


def _drawdown_report(side, sampled):
    maximum, peak, trough = sampled
    monthly = _number(side.get("max_drawdown"))
    feed.require(monthly is None or 0 <= monthly <= 1, "доля месячной просадки")
    gap = (monthly - maximum) * 100 if monthly is not None and maximum is not None else None
    result = {
        "sampled": _decimal(maximum), "monthly": _decimal(monthly), "gap_pp": _decimal(gap),
        "sampled_peak": peak, "sampled_trough": trough,
        "monthly_peak": side.get("drawdown_peak") or None, "monthly_trough": side.get("drawdown_trough") or None,
    }
    if maximum is None or monthly is None:
        result.update(status=UNKNOWN, reason="Недостаточно сохраненных оценок для сопоставления просадок")
    else:
        result["status"] = "PASS"
    return result


def _gap(point):
    _, left, right, _ = point
    return left - right if left is not None and right is not None else None


def _signs(points):
    intervals, equal_dates, intermediate = [], [], []
    previous = None
    for point in points:
        date, value = point[0], _gap(point)
        if value is None:
            continue
        if value == 0:
            equal_dates.append(date)
            if previous is not None:
                intermediate.append(date)
            continue
        sign = "POS" if value > 0 else "NEG"
        if previous is not None and previous[1] != sign:
            intervals.append({
                "start": previous[0], "end": date, "from_sign": previous[1], "to_sign": sign,
                "equal_dates": intermediate,
            })
        intermediate = []
        previous = (date, sign)
    return intervals, equal_dates


def _segment(before, after):
    start, left, right, _ = before
    end, left_close, right_close, ready = after
    old, new = left - right, left_close - right_close
    x, z = left_close / left, right_close / right
    rate = (left + right) * (x - z) / 2
    scale = old * ((x + z) / 2 - 1)
    feed.require(rate + scale == new - old, "разложение изменения разрыва")
    return {
        "start": start, "end": end, "ready": ready,
        "open_gap_usd": _decimal(old), "close_gap_usd": _decimal(new),
        "change_usd": _decimal(new - old), "widening_usd": _decimal(abs(new) - abs(old)),
        "rate_usd": _decimal(rate), "scale_usd": _decimal(scale),
        "left_return": _decimal(x - 1), "right_return": _decimal(z - 1),
    }


def _extremes(points):
    intervals = list(zip(points, points[1:]))
    if not intervals or any(_gap(p) is None for p in points):
        return None, None, UNKNOWN
    change = max(intervals, key=lambda pair: abs(_gap(pair[1]) - _gap(pair[0])))
    widening = max(intervals, key=lambda pair: abs(_gap(pair[1])) - abs(_gap(pair[0])))
    if abs(_gap(widening[1])) <= abs(_gap(widening[0])):
        return _segment(*change), None, "NONE"
    return _segment(*change), _segment(*widening), "FOUND"


def accounts(c):
    """Ряды капитала и просадок на сохраненных датах"""
    points = _points(c["years"])
    left_curve, left_sampled = _drawdown_path(points, 1)
    right_curve, right_sampled = _drawdown_path(points, 2)
    drawdowns = {
        "left": _drawdown_report(c["left"], left_sampled),
        "right": _drawdown_report(c["right"], right_sampled),
    }
    path = [
        {"date": p[0], "left": _decimal(p[1]), "right": _decimal(p[2]), "delta": _decimal(_gap(p)),
         "left_dd": _decimal(l), "right_dd": _decimal(r), "ready": p[3]}
        for p, l, r in zip(points, left_curve, right_curve, strict=True)
    ]
    intervals, equal_dates = _signs(points)
    largest_change, largest_widening, widening_status = _extremes(points)
    left_end, right_end = (_capital(c[s]["nav_usd"]) for s in ("left", "right"))
    delta = left_end - right_end if left_end is not None and right_end is not None else None
    known_path = bool(points) and all(_gap(p) is not None for p in points)
    reason = None
    if not known_path:
        reason = "На сохраненных датах есть пропуск капитала"
    elif delta is None:
        reason = "Нет конечного капитала одной из книг"
    elif any(r["status"] == UNKNOWN for r in drawdowns.values()):
        reason = "Нет помесячного максимума просадки"
    return {
        "id": c["id"], "period": c["period"], "pair": c["pair"],
        "end": c["end"], "months": c["months"], "ready": c["ready"],
        "status": "PASS" if reason is None else UNKNOWN, "reason": reason, "delta_usd": _decimal(delta),
        "substitutions": {side: _count(c[side].get("substitutions")) for side in ("left", "right")},
        "path": path, "drawdowns": drawdowns, "intervals": intervals, "equal_dates": equal_dates,
        "sign_changes_status": ("FOUND" if intervals else "NONE") if known_path else UNKNOWN,
        "largest_change": largest_change, "largest_widening": largest_widening, "widening_status": widening_status,
    }


def _shown(value, multiplier=1):
    if value is None:
        return UNKNOWN
    amount = Decimal(value) * multiplier
    text = f"{amount:,.2f}"
    return text.replace(",", " ").replace(".", ",")


def _panel(cases):
    primary = cases["STRICT/B-H"]
    result_rows = []
    for period in feed.WINDOWS:
        for pair in feed.PAIRS:
            r = cases[f"{period}/{pair}"]
            drawdowns = [
                " / ".join(_shown(r["drawdowns"][side][basis], 100) for basis in ("sampled", "monthly"))
                for side in ("left", "right")
            ]
            changes = str(len(r["intervals"])) if r["sign_changes_status"] != UNKNOWN else UNKNOWN
            result_rows.append([
                f"{period} {pair}", r["end"], _shown(r["delta_usd"]), *drawdowns, changes,
            ])
    return {
        "title": "Разница капиталов и просадки на сохраненных датах",
        "answer": f"На {primary['months']} месяцах STRICT разница B-H составила {_shown(primary['delta_usd'])} USD",
        "columns": ["Окно и пара", "Конец", "Разница NAV, USD", "Просадка слева, %", "Просадка справа, %", "Смены знака"],
        "rows": result_rows,
        "note": "Просадки по концам отрезков / по месяцам. Смены знака по сохраненным датам. "
                "FLAT включает условное продолжение после июня 2019",
    }


def study():
    cases = {c["id"]: accounts(c) for c in feed.cases()}
    feed.require(cases.keys() == {f"{p}/{pair}" for p in feed.WINDOWS for pair in feed.PAIRS}, "набор сравнений")
    return {
        "cases": cases,
        "summary": {
            "by_case": {
                key: {"delta_usd": r["delta_usd"], "drawdowns": r["drawdowns"],
                      "intervals_count": len(r["intervals"]) if r["sign_changes_status"] != UNKNOWN else None,
                      "status": r["status"]}
                for key, r in cases.items()
            },
            "bh_largest_widening": {p: cases[f"{p}/B-H"]["largest_widening"] for p in feed.WINDOWS},
        },
        "panel": _panel(cases),
    }
