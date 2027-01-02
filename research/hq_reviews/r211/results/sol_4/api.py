"""Денежные границы для порядков подстановки годовых множителей"""

from dataclasses import dataclass
from decimal import Decimal as D, DecimalException, ROUND_CEILING, ROUND_FLOOR, localcontext
from math import prod
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r211 import feed


KEYS = ("fee", "q", "r", "q_fee")
MODES = ("qr", "rq")
COMPLEMENTS = {"fee": "q_r", "q": "r_fee", "r": "q_fee", "q_fee": "r"}
PRECISION = 70
ROUNDING_SLACK = D("1e-50")


@dataclass(frozen=True)
class _Segment:
    year: int | str
    x: D
    z: D
    amounts: dict


def _text(value):
    integer, _, decimals = format(value.copy_abs() if not value else value, "f").partition(".")
    return f"{integer}.{decimals.ljust(6, '0')}"


def _interval(pair):
    return {"low": _text(pair[0]), "high": _text(pair[1])}


def _segments(rows):
    for row in rows:
        x, z = feed.factors(row)
        feed.require(x.is_finite() and z.is_finite() and min(x, z) > 0, "NONPOSITIVE_FACTOR")
        mean = feed.logmean(x, z)
        amounts = {}
        for mode in MODES:
            logs = feed.components(row, mode)
            feed.require(all(value.is_finite() for value in logs.values()), "NONFINITE_COMPONENT")
            fee, q, r = (mean * logs[key] for key in feed.KEYS)
            amounts[mode] = {
                "fee": fee, "q": q, "r": r, "q_fee": q + fee, "r_fee": r + fee, "q_r": q + r,
                "residual": (x - z) - (fee + q + r),
            }
        yield _Segment(row["year"], x, z, amounts)


def _outer(segments):
    minimum = feed.START * prod(min(s.x, s.z) for s in segments)
    maximum = feed.START * prod(max(s.x, s.z) for s in segments)
    accum = {key: (D(0), D(0)) for key in (*KEYS, "r_fee", "q_r", "residual")}
    for s in segments:
        lo = minimum / min(s.x, s.z)
        hi = maximum / max(s.x, s.z)
        for key, (lower, upper) in accum.items():
            terms = [weight * s.amounts[mode][key] for weight in (lo, hi) for mode in MODES]
            accum[key] = (lower + min(terms), upper + max(terms))
    return accum


def _intersection(direct, implied):
    low, high = max(direct[0], implied[0]), min(direct[1], implied[1])
    feed.require(low <= high + ROUNDING_SLACK, "EMPTY_INTERSECTION")
    # При совпадении границ сохраняем внешнее включение с точностью вычисления
    return (min(low, high), max(low, high))


def _sign(interval):
    low, high = interval
    if low > feed.CENT:
        return "POSITIVE"
    if high < -feed.CENT:
        return "NEGATIVE"
    return "UNKNOWN"


def _selection_alone(delta, interval):
    if delta <= feed.CENT:
        return "NONE"
    low, high = interval
    if high < delta - feed.CENT:
        return "NO"
    if low > delta + feed.CENT:
        return "GUARANTEED"
    return "UNKNOWN"


def _example(order, key, maximize):
    before = feed.START
    after = prod(s.z for s in order)
    modes = []
    total = D(0)
    for s in order:
        mode = (max if maximize else min)(MODES, key=lambda mode: s.amounts[mode][key])
        modes.append(mode)
        after /= s.z
        total += before * after * s.amounts[mode][key]
        before *= s.x
    return total, {
        "value_usd": _text(total), "years": [s.year for s in order], "modes": modes,
    }


def _witnesses(segments, key):
    # Фиксированный набор порядков дает примеры, когда их знак можно подтвердить
    rising = sorted(segments, key=lambda s: s.x / s.z)
    orders = (segments, segments[::-1], rising, rising[::-1])
    candidates = [_example(order, key, maximize) for order in orders for maximize in (False, True)]
    low, negative = min(candidates, key=lambda row: row[0])
    high, positive = max(candidates, key=lambda row: row[0])
    return {"negative": negative if low < -feed.CENT else None,
            "positive": positive if high > feed.CENT else None}


def bounds(c):
    """Ограничить четыре денежных вклада для всех допустимых порядков"""
    with localcontext(prec=PRECISION):
        segments = list(_segments(c["years"]))
        feed.require(bool(segments), "NO_SEGMENTS")
        delta = D(c["left"]["nav_usd"]) - D(c["right"]["nav_usd"])
        product_delta = feed.START * (prod(s.x for s in segments) - prod(s.z for s in segments))
        direct = _outer(segments)
        error_lo, error_hi = direct["residual"]
        total_lo, total_hi = product_delta - error_hi, product_delta - error_lo
        feed.require(max(abs(total_lo - delta), abs(total_hi - delta)) <= feed.CENT, "UNRECONCILED_CAPITAL")
        refined = {
            key: _intersection(direct[key], (total_lo - direct[other][1], total_hi - direct[other][0]))
            for key, other in COMPLEMENTS.items()
        }
        signs = {key: _sign(refined[key]) for key in KEYS}
        witnesses = {key: _witnesses(segments, key) for key in KEYS if signs[key] == "UNKNOWN"}
        return {
            "status": "PASS",
            "delta_usd": _text(delta),
            "bounds": {key: _interval(refined[key]) for key in KEYS},
            "direct_bounds": {key: _interval(direct[key]) for key in KEYS},
            "signs": signs,
            "compensation": signs["q_fee"],
            "selection_alone": _selection_alone(delta, refined["r"]),
            "sum_error_usd": _interval((total_lo - delta, total_hi - delta)),
            "witnesses": witnesses,
        }


def _failed(status, reason):
    return {
        "status": status, "reason": reason, "delta_usd": None, "compensation": "UNKNOWN",
        "selection_alone": "UNKNOWN", "bounds": {key: {"low": None, "high": None} for key in KEYS},
    }


def _case(c):
    try:
        return bounds(c)
    except (KeyError, TypeError):
        return _failed("UNKNOWN", "MISSING_VALUE")
    except (ValueError, DecimalException):
        return _failed("STOP", "INCONSISTENT_INPUT")


def _display(value, limit):
    if value is None:
        return "UNKNOWN"
    rounding = ROUND_FLOOR if limit == "low" else ROUND_CEILING
    amount = D(value).quantize(feed.CENT, rounding=rounding)
    return f"{amount:,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases):
    captions = {"POSITIVE": "Положительна", "NEGATIVE": "Отрицательна", "UNKNOWN": "Не установлена"}
    window_names = {"STRICT": "STRICT, 270 мес.", "FLAT": "FLAT, 300 мес."}
    rows = []
    for window in feed.WINDOWS:
        for pair in feed.PAIRS:
            case = cases[f"{window}/{pair}"]
            q_fee, r = case["bounds"]["q_fee"], case["bounds"]["r"]
            rows.append([
                f"{window_names[window]} / {pair}",
                _display(q_fee["low"], "low"), _display(q_fee["high"], "high"),
                _display(r["low"], "low"), _display(r["high"], "high"), captions[case["compensation"]],
            ])
    strict = cases["STRICT/B-H"]
    floor = strict["bounds"]["q_fee"]["low"]
    if strict["compensation"] == "POSITIVE":
        answer = f"В B-H за 270 месяцев доля акций с комиссией компенсирует не менее {_display(floor, 'low')} USD"
    else:
        answer = "Знак компенсации долей и комиссией в B-H за 270 месяцев не установлен"
    return {
        "title": "Как порядок подстановок влияет на объяснение разницы капиталов",
        "answer": answer,
        "columns": [
            "Окно и пара", "Доля и комиссия от, USD", "Доля и комиссия до, USD",
            "Выбор бумаг от, USD", "Выбор бумаг до, USD", "Компенсация",
        ],
        "rows": rows,
        "note": "Суммы относятся к разности конечных капиталов от старта 100 000 USD. "
                "Границы включения округлены наружу. FLAT содержит условное продолжение",
    }


def study():
    ids = tuple(f"{window}/{pair}" for window in feed.WINDOWS for pair in feed.PAIRS)
    try:
        rows = feed.cases()
    except FileNotFoundError:
        rows = []
    cases = {c["id"]: _case(c) for c in rows}
    feed.require(len(cases) == len(rows) and cases.keys() <= set(ids), "CASES")
    for key in ids:
        if key not in cases:
            cases[key] = _failed("UNKNOWN", "MISSING_CASE")
    match = {key: c["status"] for key, c in cases.items()}
    status = "STOP" if "STOP" in match.values() else "UNKNOWN" if "UNKNOWN" in match.values() else "PASS"
    return {
        "cases": cases,
        "summary": {
            "status": status,
            "by_case": {
                key: {"status": c["status"], "compensation": c["compensation"],
                      "selection_alone": c["selection_alone"]}
                for key, c in cases.items()
            },
        },
        "panel": _panel(cases),
    }
