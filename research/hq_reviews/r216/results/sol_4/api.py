"""Концентрация чувствительности к переоценке выпусков на одном снимке"""

from decimal import Decimal as D
from fractions import Fraction as Q
from itertools import accumulate
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r216 import feed


BP = 10000
FINAL_TARGETS = ("ORDER", "SCALE", "YEAR")


def _usd(value):
    return str(Q(value) / feed.USD)


def _sign(value):
    return (value > 0) - (value < 0)


def _radius(gap, sensitivity):
    if gap == 0:
        return {"status": "OK", "rho_bp": "0", "shift_bp": "0", "can_reverse_within_100pct": False}
    if sensitivity == 0:
        return {"status": "NONE", "rho_bp": None, "shift_bp": None, "reason": "ZERO_SENSITIVITY"}
    shift = -Q(gap) / sensitivity
    if abs(shift) > 1:
        return {"status": "NONE", "rho_bp": None, "shift_bp": None, "reason": "SHIFT_OVER_100_PERCENT"}
    return {
        "status": "OK", "rho_bp": str(abs(shift) * BP), "shift_bp": str(shift * BP),
        "can_reverse_within_100pct": abs(shift) < 1,
    }


def _witness(gap, ordered, count, radius, touch):
    direction = _sign(gap)
    remaining = abs(Q(gap))
    shifts = {}
    for issue, coefficient in ordered[:count]:
        limit = min(radius, remaining / abs(coefficient)) if touch else radius
        shift = -direction * _sign(coefficient) * limit
        shifts[issue] = str(shift * BP)
        remaining -= abs(coefficient) * limit
    achieved = direction * remaining
    feed.require((touch and achieved == 0) or (not touch and direction * achieved < 0), "WITNESS")
    return {"shifts_bp": shifts, "gap_usd": _usd(achieved)}


def _counts(gap, ordered, prefix, bp, witnesses):
    radius = Q(bp, BP)
    erosion = abs(gap)
    touch = next((k for k, v in enumerate(prefix) if radius * v >= erosion), None)
    reverse = next((k for k, v in enumerate(prefix) if radius * v > erosion), None) if gap else None
    maximum = radius * prefix[-1]
    limiting_reason = "ZERO_SENSITIVITY" if not prefix[-1] else "INSUFFICIENT_CAPACITY"
    if not gap:
        reverse_reason = "INITIAL_TIE_NO_SIGN"
    elif reverse is not None:
        reverse_reason = None
    elif maximum == erosion:
        reverse_reason = "TOUCH_ONLY_AT_LIMIT"
    else:
        reverse_reason = limiting_reason
    result = {
        "status": "OK" if touch is not None else "NONE",
        "touch": touch, "reverse": reverse,
        "touch_reason": limiting_reason if touch is None else None,
        "reverse_reason": reverse_reason,
        "gap_bounds_usd": {"low": _usd(gap - maximum), "high": _usd(gap + maximum)},
    }
    if witnesses:
        result["touch_witness"] = _witness(gap, ordered, touch, radius, True) if touch is not None else None
        result["reverse_witness"] = _witness(gap, ordered, reverse, radius, False) if reverse is not None else None
    return result


def _target(gap, coefficients, prices, q, final, detail):
    ordered = sorted(((issue, a) for issue, a in coefficients.items() if a),
                     key=lambda row: (-abs(row[1]), row[0]))
    prefix = tuple(accumulate((abs(a) for _, a in ordered), initial=Q(0)))
    total = prefix[-1]
    market_loading = sum(coefficients.values())
    lead, lead_loading = ordered[0] if ordered and gap else (None, Q(0))
    single = _radius(gap, lead_loading)
    single["issue"] = lead
    if final and lead is not None and single["shift_bp"] is not None:
        price = prices[lead]
        single["mark_price_usd"] = _usd(price)
        single["touch_price_usd"] = _usd(price * (1 + Q(single["shift_bp"]) / BP))
    market = _radius(gap, market_loading)
    market["loading_usd"] = _usd(market_loading)
    market["rise_100_bp_change_usd"] = _usd(Q(market_loading, 100))
    full = _radius(gap, total)
    del full["shift_bp"]

    result = {
        "status": "OK", "q": str(q), "gap_usd": _usd(gap),
        "sensitive_issues": len(ordered), "absolute_loading_usd": _usd(total),
        "single_bp": single["rho_bp"], "market_bp": market["rho_bp"],
        "single": single, "market": market, "full": full,
        "counts": {str(bp): _counts(gap, ordered, prefix, bp, final) for bp in feed.STRESS},
    }
    if detail:
        top = prefix[min(3, len(ordered))]
        result["top_three"] = {
            "issues": [{"issue": issue, "loading_usd": _usd(a)} for issue, a in ordered[:3]],
            "absolute_usd": _usd(top),
            "rest_absolute_usd": _usd(total - top),
            "share": str(top / total) if total else None,
        }
    return result


def _validate_book(c, name):
    book = c["books"][name]
    fields = ("nav", "equity", "cash", "pending", "rights")
    feed.require(all(type(book[key]) is int for key in fields) and book["nav"] > 0, "BOOK_UNITS")
    feed.require(book["nav"] == sum(book[key] for key in fields[1:]), "NAV_BALANCE")
    equity = 0
    for issue, shares in book["shares"].items():
        price = c["prices"][issue]
        feed.require(type(shares) is int and shares > 0 and type(price) is int and price > 0, "POSITION_PRICE")
        equity += shares * price
    feed.require(book["equity"] == equity, "EQUITY_BALANCE")


def _invalid(status, reason):
    return {"status": status, "reason": reason, "single_bp": None, "market_bp": None,
            "counts": {str(bp): {"status": status, "touch": None, "reverse": None,
                                "touch_reason": reason, "reverse_reason": reason}
                       for bp in feed.STRESS}}


def _failure(exc, missing, invalid):
    if isinstance(exc, (KeyError, TypeError)):
        return _invalid("UNKNOWN", missing)
    message = str(exc)
    return _invalid("STOP", message[5:] if message.startswith("STOP ") else invalid)


def _status(values):
    values = set(values)
    return "STOP" if "STOP" in values else "UNKNOWN" if "UNKNOWN" in values else "OK"


def concentration(c):
    """Найти точные минимумы числа выпусков для заданных радиусов цены"""
    final = c["id"] == feed.FINAL
    invalid_books = {}
    for name in feed.BOOKS:
        try:
            _validate_book(c, name)
        except (KeyError, TypeError, ValueError) as exc:
            invalid_books[name] = _failure(exc, "MISSING_BOOK_OR_PRICE", "INCONSISTENT_BOOK")

    pairs = {}
    for pair in feed.PAIRS:
        l, r = pair.split("-")
        defaults = {"ORDER": Q(1), "SCALE": Q(201, 200), "YEAR": None} if final else {"ORDER": Q(1)}
        blocked = [invalid_books[m] for m in (l, r) if m in invalid_books]
        if blocked:
            error = next((x for x in blocked if x["status"] == "STOP"), blocked[0])
            pairs[pair] = {"status": error["status"], "targets": {key: error for key in defaults}}
            continue

        year_error = None
        try:
            targets = feed.targets(c, pair)
        except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
            targets = defaults
            year_error = _failure(exc, "MISSING_YEAR_REFERENCE", "INVALID_YEAR_REFERENCE")
        results = {}
        for key, q in targets.items():
            if q is None:
                results[key] = year_error or _invalid("UNKNOWN", "MISSING_TARGET")
                continue
            try:
                feed.require(q > 0, "NONPOSITIVE_TARGET")
                gap, coefficients = feed.linear(c, pair, q)
                results[key] = _target(gap, coefficients, c["prices"], q, final, final and pair in ("B-M", "H-M"))
            except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
                results[key] = _failure(exc, "MISSING_TARGET_INPUT", "INVALID_TARGET")
        pairs[pair] = {"status": _status(row["status"] for row in results.values()), "targets": results}
    return {"status": _status(row["status"] for row in pairs.values()), "phase": c.get("phase"), "pairs": pairs}


def _display(value):
    if value is None:
        return "нет"
    q = Q(value)
    return f"{D(q.numerator) / D(q.denominator):,.2f}".replace(",", " ").replace(".", ",")


def _failed_final():
    return {"status": "UNKNOWN", "pairs": {
        pair: {"status": "UNKNOWN", "targets": {key: _invalid("UNKNOWN", "MISSING_FINAL") for key in FINAL_TARGETS}}
        for pair in feed.PAIRS
    }}


def _panel(final):
    rows = []
    for pair in feed.PAIRS:
        for key in FINAL_TARGETS:
            row = final["pairs"][pair]["targets"][key]
            label = f"{pair} / {key}"
            if row["status"] != "OK":
                rows.append([label, *([row["status"]] * 5)])
                continue
            counts = tuple(row["counts"][str(s)] for s in feed.STRESS)
            touch, reverse = (
                " / ".join("нет" if r[name] is None else str(r[name]) for r in counts)
                for name in ("touch", "reverse")
            )
            rows.append([
                label, _display(row["gap_usd"]), _display(row["single_bp"]), _display(row["market_bp"]),
                touch, reverse,
            ])
    main = final["pairs"]["B-M"]["targets"]["ORDER"]
    answer = (
        f"30.12.2020 для смены знака B-M при допуске 5% нужны {main['counts']['500']['reverse']} выпусков"
        if main["status"] == "OK" and main["counts"]["500"]["reverse"] is not None
        else "На последнюю дату вывод о минимуме для смены знака B-M отсутствует"
    )
    return {
        "title": "Сколько выпусков меняют результат при переоценке",
        "answer": answer,
        "columns": [
            "Пара и ориентир", "Разность к ориентиру, USD", "Один выпуск, б.п.",
            "Общий сдвиг, б.п.", "Касание 1 / 5 / 10%, выпусков",
            "Смена знака 1 / 5 / 10%, выпусков",
        ],
        "rows": rows,
        "note": "Снимок целых акций на 30.12.2020 в фазе PLAN_CLOSE_3. Радиусы от цены выпуска. "
                "SCALE и YEAR задают множители сравнения. Нет означает недостижимость в указанной области",
    }


def study():
    try:
        cases_in = feed.cases()
    except FileNotFoundError:
        cases_in = []
    cases = {c["id"]: concentration(c) for c in cases_in}
    feed.require(len(cases) == len(cases_in), "DUPLICATE_DATE")
    final = cases[feed.FINAL] if feed.FINAL in cases else _failed_final()
    final_summary = {}
    stability = {}
    for pair in feed.PAIRS:
        final_summary[pair] = {}
        for key, row in final["pairs"][pair]["targets"].items():
            final_summary[pair][key] = {
                "status": row["status"],
                "gap_usd": row.get("gap_usd"),
                "single_bp": row["single_bp"],
                "market_bp": row["market_bp"],
                "reverse": {bp: value["reverse"] for bp, value in row["counts"].items()},
            }
        known = [row["pairs"][pair]["targets"]["ORDER"] for row in cases.values()
                 if row["pairs"][pair]["targets"]["ORDER"]["status"] == "OK"]
        stability[pair] = {
            "known_dates": len(known),
            "reverse_dates": {str(bp): sum(r["counts"][str(bp)]["reverse"] is not None for r in known)
                              for bp in feed.STRESS},
        }
    status = _status([final["status"], *(c["status"] for c in cases.values())])
    if len(cases) != 13 and status == "OK":
        status = "UNKNOWN"
    return {
        "cases": cases,
        "summary": {
            "status": status, "dates": len(cases), "final_date": feed.FINAL,
            "final": final_summary, "order_over_dates": stability,
        },
        "panel": _panel(final),
    }
