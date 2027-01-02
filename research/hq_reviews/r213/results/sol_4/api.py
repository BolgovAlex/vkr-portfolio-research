"""Разные цены полного выхода на последней отметке R213"""

from decimal import Decimal as D, DecimalException, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r213 import feed


CENT = D("0.01")
OUTPUT_UNIT = D("0.00000001")
SIDES = ("left", "right")
GRID_MAX = max(feed.SLIPS)


def _decimal(value):
    return format(value.copy_abs() if not value else value, "f")


def _outward(value, unit, rounding):
    if value is None:
        return None
    return _decimal(value.quantize(unit, rounding=rounding))


def _interval(pair):
    return {
        "low": _outward(pair[0], OUTPUT_UNIT, ROUND_FLOOR),
        "high": _outward(pair[1], OUTPUT_UNIT, ROUND_CEILING),
    }


def _scale(pair, factor):
    a, b = (x * factor for x in pair)
    return min(a, b), max(a, b)


def _log_bp(left, right, months):
    feed.require(min(left[0], right[0]) > 0, "NONPOSITIVE_AFTER_USD")
    return (
        (left[0] / right[1]).ln() * feed.BP / months,
        (left[1] / right[0]).ln() * feed.BP / months,
    )


def _relative(left, right, target):
    if left[0] > target * right[1]:
        return "ABOVE"
    if left[1] < target * right[0]:
        return "BELOW"
    return "UNKNOWN"


def _decision(left, right, utility_ratio):
    sign = {"ABOVE": "POSITIVE", "BELOW": "NEGATIVE", "UNKNOWN": "UNKNOWN"}
    return {
        "sign": sign[_relative(left, right, D(1))],
        "utility": _relative(left, right, utility_ratio),
    }


def _model_cost(at_mark, shifted, fee, slip_bp):
    slip_loss = shifted["slip_usd"]
    fee_base_change = _scale(slip_loss, -fee)
    extra_loss = _scale(slip_loss, 1 - fee)
    return {
        "slip_usd": _interval(slip_loss),
        "sale_usd": _interval(shifted["sale_usd"]),
        "fee_at_mark_usd": _interval(at_mark["fee_usd"]),
        "fee_usd": _interval(shifted["fee_usd"]),
        "fee_base_change_usd": _interval(fee_base_change),
        "extra_loss_usd": _interval(extra_loss),
        "total_loss_usd": _interval(shifted["loss_usd"]),
        "extra_loss_bp_of_nav": _decimal(slip_bp * (1 - fee) * shifted["weight"]),
        "total_loss_bp_of_nav": _decimal((1 - shifted["factor"]) * feed.BP),
    }


def _cell(at_mark, shifted, fee, slip, months, utility_ratio):
    common = [shifted[side]["after_usd"] for side in SIDES]
    independent = [(shifted[side]["after_usd"][0], at_mark[side]["after_usd"][1]) for side in SIDES]
    return {
        "status": "OK",
        "common_usd": _interval(feed.delta(*common)),
        "independent_usd": _interval(feed.delta(*independent)),
        "common_bp": _interval(_log_bp(*common, months)),
        "independent_bp": _interval(_log_bp(*independent, months)),
        "common_decision": _decision(*common, utility_ratio),
        "independent_decision": _decision(*independent, utility_ratio),
        "price_cost_bp": {
            "slip": _decimal(D(slip)),
            "fee_base_change": _decimal(-D(slip) * fee),
            "extra_loss": _decimal(D(slip) * (1 - fee)),
            "total_loss": _decimal(fee * feed.BP + D(slip) * (1 - fee)),
        },
        "exit_cost": {side: _model_cost(at_mark[side], shifted[side], fee, D(slip)) for side in SIDES},
    }


def _threshold(c, at_mark, fee, target):
    left = at_mark["left"]["after_usd"]
    right = at_mark["right"]["after_usd"]
    baseline = _relative(left, right, target)
    if baseline == "UNKNOWN":
        return {
            "status": "UNKNOWN", "reason": "BASELINE_HAS_NO_STRICT_SIDE", "baseline": baseline,
            "threshold_bp": None, "side": None, "book": None, "holds_through_100_bp": False,
        }
    if baseline == "ABOVE":
        side, gap = "left", left[0] - target * right[1]
    else:
        side, gap = "right", right[0] - left[1] / target

    # Цена ухудшается на стороне, задающей ближайший к порогу конец отношения
    slope = at_mark[side]["stocks_usd"][0] * (1 - fee)
    result = {
        "status": "OK", "baseline": baseline, "side": side, "book": c[side]["book"],
        "gap_usd": _decimal(gap), "threshold_bp": None, "holds_through_100_bp": True,
    }
    if slope == 0:
        return {**result, "region": "NONE", "reason": "NO_STOCKS_ON_BINDING_SIDE"}
    if gap > slope:
        return {**result, "region": "NONE", "reason": "ABOVE_100_PERCENT_OF_PRICE"}
    threshold_bp = gap * feed.BP / slope
    return {
        **result,
        "threshold_bp": _decimal(threshold_bp),
        "region": "CONDITIONAL" if threshold_bp > GRID_MAX else "IN_GRID",
        "holds_through_100_bp": threshold_bp > GRID_MAX,
    }


def _failed_level(status, reason):
    empty = _interval((None, None))
    return {
        "status": status, "reason": reason, "common_usd": empty.copy(), "independent_usd": empty.copy(),
        "common_bp": empty.copy(), "independent_bp": empty.copy(),
        "common_decision": {"sign": "UNKNOWN", "utility": "UNKNOWN"},
        "independent_decision": {"sign": "UNKNOWN", "utility": "UNKNOWN"},
    }


def _failed_rate(status, reason):
    grid = {str(slip): _failed_level(status, reason) for slip in feed.SLIPS}
    extra = {key: {"status": status, "reason": reason, "threshold_bp": None} for key in ("sign", "utility")}
    return grid, extra


def _rate(c, rate):
    months = c["months"]
    feed.require(type(months) is int and months > 0, "MONTHS")
    fee = D(rate) / feed.BP
    utility_ratio = (feed.DELTA * months / feed.BP).exp()
    at_mark = {side: feed.close(c, side, rate, 0) for side in SIDES}
    grid = {}
    for slip in feed.SLIPS:
        shifted = at_mark if slip == 0 else {side: feed.close(c, side, rate, slip) for side in SIDES}
        grid[str(slip)] = _cell(at_mark, shifted, fee, slip, months, utility_ratio)
    return grid, {
        "sign": _threshold(c, at_mark, fee, D(1)),
        "utility": _threshold(c, at_mark, fee, utility_ratio),
    }


def _status(values):
    values = set(values)
    return "STOP" if "STOP" in values else "UNKNOWN" if "UNKNOWN" in values else "OK"


def execution(c):
    """Сравнить общий заданный сдвиг с независимым диапазоном до этого сдвига"""
    levels, extra = {}, {}
    with localcontext(prec=65):
        for rate in feed.RATES:
            try:
                grid, thresholds = _rate(c, rate)
            except (KeyError, TypeError):
                grid, thresholds = _failed_rate("UNKNOWN", "MISSING_CLOSE_INPUT")
            except (ValueError, DecimalException):
                grid, thresholds = _failed_rate("STOP", "INCONSISTENT_CLOSE_INPUT")
            levels[str(rate)], extra[str(rate)] = grid, thresholds
    return {"status": _status(row["0"]["status"] for row in levels.values()), "levels": levels, "extra": extra}


def _failed_case():
    levels, extra = {}, {}
    for rate in feed.RATES:
        levels[str(rate)], extra[str(rate)] = _failed_rate("UNKNOWN", "MISSING_CASE")
    return {"status": "UNKNOWN", "levels": levels, "extra": extra}


def _money(interval):
    if interval["low"] is None or interval["high"] is None:
        return "UNKNOWN"
    lo = D(interval["low"]).quantize(CENT, rounding=ROUND_FLOOR)
    hi = D(interval["high"]).quantize(CENT, rounding=ROUND_CEILING)
    return f"{lo:,.2f} до {hi:,.2f}".replace(",", " ").replace(".", ",")


def _display_threshold(row):
    if row["threshold_bp"] is None:
        return "Вне диапазона цен" if row.get("region") == "NONE" else "UNKNOWN"
    value = f"{D(row['threshold_bp']):.2f}".replace(".", ",")
    book = row["book"]
    return f"{book} / {value} условно" if row["region"] == "CONDITIONAL" else f"{book} / {value}"


def _panel(cases):
    rows = []
    for period in feed.PERIODS:
        for pair in feed.PAIRS:
            case = cases[f"{period}/{pair}"]
            at_mark, stress = (case["levels"]["10"][slip] for slip in ("0", str(GRID_MAX)))
            thresholds = case["extra"]["10"]
            rows.append([
                f"{period} / {pair}", _money(at_mark["common_usd"]), _money(stress["common_usd"]),
                _money(stress["independent_usd"]),
                _display_threshold(thresholds["sign"]), _display_threshold(thresholds["utility"]),
            ])
    main = cases["STRICT/H-M"]["levels"]["10"]["0"]
    answer = (
        f"В STRICT разность H-M после выхода по отметке составляет от {_money(main['common_usd'])} USD"
        if main["status"] == "OK" else "Разность H-M после выхода по отметке неизвестна"
    )
    return {
        "title": "Как разные цены последней продажи меняют разность капиталов",
        "answer": answer,
        "columns": [
            "Окно и пара", "По отметке, USD", "Общий сдвиг 100 б.п., USD",
            "Независимо до 100 б.п., USD", "Граница знака, книга / б.п.",
            "Граница полезности, книга / б.п.",
        ],
        "rows": rows,
        "note": "Комиссия 10 б.п. начисляется на сумму продажи. Сдвиг дан в б.п. исходной цены. "
                "Пороги выше 100 б.п. условны. FLAT содержит условное продолжение",
    }


def study():
    ids = tuple(f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS)
    try:
        cases_in = feed.cases()
    except FileNotFoundError:
        cases_in = []
    cases = {c["id"]: execution(c) for c in cases_in}
    feed.require(len(cases) == len(cases_in) and cases.keys() <= set(ids), "CASES")
    for key in ids:
        if key not in cases:
            cases[key] = _failed_case()
    primary = cases["STRICT/H-M"]
    at_mark, stress = (primary["levels"]["10"][slip] for slip in ("0", str(GRID_MAX)))
    return {
        "cases": cases,
        "summary": {
            "status": _status(c["status"] for c in cases.values()),
            "main_case": "STRICT/H-M", "fee_bp": 10, "slip_bp": 0,
            "at_mark": {
                "difference_usd": at_mark["independent_usd"], "mean_bp": at_mark["independent_bp"],
                **at_mark["independent_decision"],
            },
            "up_to_100_bp": {
                "difference_usd": stress["independent_usd"], "mean_bp": stress["independent_bp"],
                **stress["independent_decision"],
            },
            "thresholds": primary["extra"]["10"],
        },
        "panel": _panel(cases),
    }
