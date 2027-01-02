"""Уплаченные комиссии и их вклад в относительный рост"""

from decimal import Context, Decimal, InvalidOperation, localcontext
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r211 import feed


def _number(row, key):
    value = row.get(key)
    if value is None or value == "":
        return None
    try:
        number = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError("STOP формат денежного поля") from None
    feed.require(number.is_finite(), "конечность чисел")
    return number


def _difference(left, right):
    return None if left is None or right is None else left - right


def _text(number):
    if number is None:
        return None
    whole, _, part = format(number or Decimal(0), "f").partition(".")
    return whole + "." + part.rstrip("0").ljust(6, "0")


def _book(row):
    buys, sells, turnover, fees = (_number(row, key) for key in ("buy_usd", "sell_usd", "turnover", "fees_usd"))
    feed.require(all(value is None or value >= 0 for value in (buys, sells, turnover, fees)),
                 "отрицательный оборот или платеж")
    volume = buys + sells if buys is not None and sells is not None else None
    if volume is not None and turnover is not None:
        feed.require((volume == 0) == (turnover == 0), "нулевой оборот при ненулевом объеме или наоборот")
    if volume is not None and fees is not None:
        feed.require(abs(fees - feed.RATE * volume) <= feed.CENT, "тариф и платеж не сходятся до цента")
    return {
        "volume_usd": volume,
        "turnover": turnover,
        "scale_usd": volume / turnover if volume is not None and turnover else None,
        "fees_usd": fees,
    }


def _year_fees(years):
    known = []
    for year in years or []:
        fee_delta = _difference(_number(year.get("left") or {}, "fees"), _number(year.get("right") or {}, "fees"))
        if fee_delta is not None:
            known.append((year, fee_delta))
    largest = sorted(known, key=lambda row: abs(row[1]), reverse=True)[:3]
    rows = []
    for year, fee_delta in largest:
        fee_log = _number(year.get("log_bp") or {}, "fee")
        rows.append({
            "year": year["year"],
            "end": year["end"],
            "paid_delta_usd": _text(fee_delta),
            "fee_log_bp": _text(fee_log),
            "relative_cost_bp": _text(-fee_log) if fee_log is not None else None,
        })
    return rows, len(known)


def expenses(c):
    """Раскладывает разность платежей на относительный оборот и масштаб"""
    with localcontext(Context(prec=60)):
        left_input, right_input = (c.get(side) or {} for side in ("left", "right"))
        left, right = _book(left_input), _book(right_input)
        left_nav, right_nav = (_number(row, "nav_usd") for row in (left_input, right_input))
        feed.require(all(value is None or value > 0 for value in (left_nav, right_nav)), "конечный капитал")

        paid_delta = _difference(left["fees_usd"], right["fees_usd"])
        turnover_delta = _difference(left["turnover"], right["turnover"])
        scale_delta = _difference(left["scale_usd"], right["scale_usd"])
        volume_delta = _difference(left["volume_usd"], right["volume_usd"])
        implied_paid = feed.RATE * volume_delta if volume_delta is not None else None
        residual = _difference(paid_delta, implied_paid)
        if residual is not None:
            feed.require(abs(residual) <= feed.CENT, "разность платежей и тариф не сходятся до цента")
        turnover_effect = scale_effect = dominant = None
        reasons = []
        if scale_delta is not None:
            mean_scale = (left["scale_usd"] + right["scale_usd"]) / 2
            mean_turnover = (left["turnover"] + right["turnover"]) / 2
            turnover_effect = feed.RATE * mean_scale * turnover_delta
            scale_effect = feed.RATE * mean_turnover * scale_delta
            if abs(scale_effect) > abs(turnover_effect):
                dominant = "SCALE"
            elif abs(scale_effect) < abs(turnover_effect):
                dominant = "TURNOVER"
            else:
                dominant = "TIE"
            reference = implied_paid if paid_delta is None else paid_delta
            feed.require(abs(reference - turnover_effect - scale_effect) <= feed.CENT,
                         "разность платежей не разложена до цента")
        elif left["turnover"] == 0 or right["turnover"] == 0:
            reasons.append("средний капитал при нулевом обороте неизвестен")
        else:
            reasons.append("недостаточно данных об объеме или обороте")

        fee_log = _number(c.get("log_bp") or {}, "fee")
        linear_log = -feed.BP * feed.RATE * turnover_delta if turnover_delta is not None else None
        delta = _difference(left_nav, right_nav)
        if None in (delta, paid_delta, fee_log, linear_log):
            reasons.append("не хватает итогов капитала, платежей или относительных расходов")

        years = c.get("years")
        top_years, year_support = _year_fees(years)
        if not years or year_support != len(years) or any(row["fee_log_bp"] is None for row in top_years):
            reasons.append("годовые расходы известны частично")

        return {
            "status": "UNKNOWN" if reasons else "OK",
            "reason": ", ".join(reasons) if reasons else None,
            "delta_usd": _text(delta),
            "left": {key: _text(value) for key, value in left.items()},
            "right": {key: _text(value) for key, value in right.items()},
            "paid_delta_usd": _text(paid_delta),
            "turnover_effect_usd": _text(turnover_effect),
            "scale_effect_usd": _text(scale_effect),
            "paid_residual_usd": _text(residual),
            "dominant_effect": dominant,
            "fee_log_bp": _text(fee_log),
            "linear_log_bp": _text(linear_log),
            "linear_gap_bp": _text(_difference(fee_log, linear_log)),
            "relative_cost_bp": _text(-fee_log) if fee_log is not None else None,
            "opposite_cost_order": None if None in (paid_delta, fee_log) else paid_delta * fee_log > 0,
            "top_years": top_years,
            "year_fee_support": year_support,
        }


def _display(value, decimals=2):
    if value is None:
        return "UNKNOWN"
    return format(Decimal(value), f"+,.{decimals}f").replace(",", " ").replace(".", ",")


def _panel(cases):
    primary = cases["STRICT/B-H"]
    values = (
        ("paid_delta_usd", 2), ("turnover_effect_usd", 2), ("scale_effect_usd", 2),
        ("fee_log_bp", 4), ("linear_log_bp", 4),
    )
    return {
        "title": "Как масштаб счета меняет сравнение комиссий",
        "answer": (f"За 270 месяцев STRICT разность B-H по платежам {_display(primary['paid_delta_usd'])} USD, "
                   f"по вкладу комиссий в рост {_display(primary['fee_log_bp'])} лог-б.п."),
        "columns": ["Окно и пара", "Платежи, USD", "Эффект оборота, USD", "Эффект масштаба, USD",
                    "Комиссии, лог-б.п.", "Линейно, лог-б.п."],
        "rows": [
            [key.replace("/", " "), *(_display(row[field], decimals) for field, decimals in values)]
            for key, row in cases.items()
        ],
        "note": ("Левая книга минус правая. Комиссия 3 б.п. на сторону, оборот включает покупки и продажи. "
                 "Долларовые слагаемые округлены отдельно. Положительный вклад в рост означает меньшую "
                 "относительную потерю левой книги. FLAT содержит условное продолжение после июня 2019 года"),
    }


def study():
    records = feed.cases()
    by_id = {c["id"]: expenses(c) for c in records}
    ids = [f"{window}/{pair}" for window in feed.WINDOWS for pair in feed.PAIRS]
    feed.require(len(records) == len(by_id) and by_id.keys() == set(ids), "ключи шести сравнений")
    cases = {key: by_id[key] for key in ids}
    return {
        "cases": cases,
        "summary": {
            "status": "OK" if all(row["status"] == "OK" for row in cases.values()) else "UNKNOWN",
            "primary": "STRICT/B-H",
            "opposite_cost_order": [key for key, row in cases.items() if row["opposite_cost_order"]],
            "bh_by_window": {
                window: {key: cases[f"{window}/B-H"][key] for key in (
                    "paid_delta_usd", "turnover_effect_usd", "scale_effect_usd", "fee_log_bp", "linear_log_bp",
                )}
                for window in feed.WINDOWS
            },
        },
        "panel": _panel(cases),
    }
