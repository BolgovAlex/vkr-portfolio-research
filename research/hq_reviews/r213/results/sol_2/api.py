"""Денежная ведомость последней продажи по готовым оценкам R213."""

import sys
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r213 import feed


SIDES = ("left", "right")
LEDGER = ("cash_usd", "stocks_usd", "sale_usd", "fee_usd", "due_usd", "loss_usd", "after_usd")
MAX_SLIP = max(feed.SLIPS)
SHORTCUTS = ("weight_80", "fixed_cash3")
OUTPUT_PRECISION = Decimal("0.000000000001")
CENT = Decimal("0.01")


def _rounded(value, quantum, rounding):
    number = value.quantize(quantum, rounding=rounding)
    return number if number else number.copy_abs()


def _interval(bounds):
    low, high = bounds
    return {
        "low": format(_rounded(low, OUTPUT_PRECISION, ROUND_FLOOR), "f"),
        "high": format(_rounded(high, OUTPUT_PRECISION, ROUND_CEILING), "f"),
    }


def _gap(status):
    reason = (
        "отсутствует конечная оценка или исходная касса"
        if status == "UNKNOWN"
        else "противоречие оценки или нарушение баланса продажи"
    )
    return {"status": status, "reason": reason}


def _verify_balance(trade):
    fields = ("nav_usd", *LEDGER, "slip_usd")
    for nav, cash, stocks, sale, fee, due, loss, after, slip in zip(*(trade[k] for k in fields)):
        tolerance = nav * Decimal("1e-50")
        residuals = (
            nav - cash - stocks,
            stocks - sale - slip,
            sale - fee - due,
            loss - slip - fee,
            after - cash - due,
            nav - after - loss,
        )
        feed.require(all(abs(value) <= tolerance for value in residuals), "баланс продажи")


def _close(c, side, rate, slip):
    account = c[side]
    level = c["levels"].get(str(rate)) or {}
    band = level.get(side + "_usd") or {}
    required = (account.get("nav3_usd"), account.get("cash3_usd"), band.get("low"), band.get("high"))
    if any(value in (None, "", "UNKNOWN") for value in required):
        return None, "UNKNOWN"
    try:
        trade = feed.close(c, side, rate, slip)
        _verify_balance(trade)
    except (ValueError, ArithmeticError):
        return None, "STOP"
    return trade, "OK"


def _cell(left, right):
    left_trade, left_status = left
    right_trade, right_status = right
    row = {}
    for side, (trade, status) in zip(SIDES, (left, right)):
        row[side] = _gap(status) if trade is None else {key: _interval(trade[key]) for key in LEDGER}
    if left_trade is None or right_trade is None:
        status = "STOP" if "STOP" in (left_status, right_status) else "UNKNOWN"
        return dict(row, **_gap(status))
    row["status"] = "OK"
    row["difference_usd"] = _interval(feed.delta(left_trade["after_usd"], right_trade["after_usd"]))
    row["change_usd"] = _interval(feed.delta(right_trade["loss_usd"], left_trade["loss_usd"]))
    return row


def _capital_errors(stock_errors, rate):
    estimate = {
        "status": "OK",
        "stocks_error_usd": {side: _interval(bounds) for side, bounds in zip(SIDES, stock_errors)},
        "after_error_usd": {},
    }
    fee = Decimal(rate) / feed.BP
    for slip in (0, MAX_SLIP):
        shift = Decimal(slip) / feed.BP
        loss_per_dollar = shift + (1 - shift) * fee
        left, right = [(-high * loss_per_dollar, -low * loss_per_dollar) for low, high in stock_errors]
        estimate["after_error_usd"][str(slip)] = {
            "left": _interval(left),
            "right": _interval(right),
            "difference_usd": _interval(feed.delta(left, right)),
        }
    return estimate


def _shortcuts(c, rate, trades):
    status = "STOP" if any(status == "STOP" for _, status in trades) else "UNKNOWN"
    if any(trade is None for trade, _ in trades):
        return {key: _gap(status) for key in SHORTCUTS}

    left, right = [trade for trade, _ in trades]
    weight_error = [
        sorted((Decimal("0.8") - trade["weight"]) * nav for nav in trade["nav_usd"])
        for trade in (left, right)
    ]
    error = {"weight_80": _capital_errors(weight_error, rate)}

    cash3 = [Decimal(c[side]["cash3_usd"]) for side in SIDES]
    if any(cash > trade["nav_usd"][0] for cash, trade in zip(cash3, (left, right))):
        error["fixed_cash3"] = {
            "status": "STOP",
            "reason": "исходная касса выше нижней границы конечного капитала",
        }
    else:
        cash_error = [
            tuple(cash - old for cash in trade["cash_usd"])
            for old, trade in zip(cash3, (left, right))
        ]
        error["fixed_cash3"] = _capital_errors(cash_error, rate)
    return error


def statement(c):
    """Провести полную продажу на общей сетке тарифов и сдвигов."""
    period, pair = c["period"], c["pair"]
    feed.require(
        feed.PERIODS.get(period) == (c["months"], c["end"], c["ready"])
        and pair in feed.PAIRS
        and pair == f'{c["left"]["book"]}-{c["right"]["book"]}'
        and c["id"] == f"{period}/{pair}",
        "календарь или пара",
    )
    levels, extra = {}, {}
    with localcontext() as ctx:
        ctx.prec = 70
        for rate in feed.RATES:
            rows = {}
            for slip in feed.SLIPS:
                trades = tuple(_close(c, side, rate, slip) for side in SIDES)
                rows[str(slip)] = _cell(*trades)
                if slip == 0:
                    extra[str(rate)] = _shortcuts(c, rate, trades)
            levels[str(rate)] = rows
    statuses = {cell["status"] for rows in levels.values() for cell in rows.values()}
    result = {"status": "OK", "months": c["months"], "end": c["end"], "levels": levels, "extra": extra}
    if "STOP" in statuses:
        result.update(_gap("STOP"))
    elif "UNKNOWN" in statuses:
        result.update(_gap("UNKNOWN"))
    return result


def _largest_errors(cases):
    maxima = {}
    for method in SHORTCUTS:
        best = {"account": None, "difference": None}
        complete = True
        for key, case in cases.items():
            for rate, shortcuts in case["extra"].items():
                estimate = shortcuts[method]
                if estimate["status"] != "OK":
                    complete = False
                    continue
                errors = estimate["after_error_usd"][str(MAX_SLIP)]
                for field, interval in errors.items():
                    scope = "account" if field in SIDES else "difference"
                    bound = max(Decimal(interval[k]).copy_abs() for k in ("low", "high"))
                    current = best[scope]
                    if current is None or bound > Decimal(current["abs_error_upper_usd"]):
                        best[scope] = {
                            "case": key,
                            "fee_bp": int(rate),
                            "slip_bp": MAX_SLIP,
                            "field": field,
                            "abs_error_upper_usd": format(bound, "f"),
                        }
        best["status"] = "OK" if complete else "UNKNOWN"
        if not complete:
            best["reason"] = "крупнейшая граница среди рассчитанных приближений"
        maxima[method] = best
    return maxima


def _money_band(interval, missing="UNKNOWN"):
    if interval is None:
        return missing
    with localcontext() as ctx:
        ctx.prec = 70
        low = _rounded(Decimal(interval["low"]), CENT, ROUND_FLOOR)
        high = _rounded(Decimal(interval["high"]), CENT, ROUND_CEILING)
    return f"от {low:,.2f} до {high:,.2f}".replace(",", " ").replace(".", ",")


def _panel(cases):
    grid = (
        ("STRICT/H-M", 10), ("STRICT/H-M", 3), ("STRICT/B-H", 10), ("STRICT/H-E", 10),
        ("FLAT/H-M", 10), ("FLAT/B-H", 10), ("FLAT/H-E", 10),
    )
    primary = cases["STRICT/H-M"]["levels"]["10"]["0"]
    amount = _money_band(primary.get("difference_usd"), primary["status"])
    answer = f"Разница H минус M после полной продажи на 270 месяцах STRICT при 10 б.п. - {amount}"
    if primary["status"] == "OK":
        answer += " USD"

    rows = []
    for key, rate in grid:
        case = cases[key]
        row = case["levels"][str(rate)]["0"]
        period, pair = key.split("/")
        left, right = row["left"], row["right"]
        rows.append([
            f'{period}, {case["months"]} мес., {pair}',
            str(rate),
            _money_band(left.get("loss_usd"), left.get("status", "UNKNOWN")),
            _money_band(right.get("loss_usd"), right.get("status", "UNKNOWN")),
            _money_band(row.get("difference_usd"), row["status"]),
            _money_band(row.get("change_usd"), row["status"]),
        ])
    return {
        "title": "Разница капитала после полной продажи по последней отметке",
        "answer": answer,
        "columns": [
            "Окно и пара", "Тариф на сторону, б.п.", "Издержки слева, USD",
            "Издержки справа, USD", "Разница после продажи, USD", "Изменение разницы, USD",
        ],
        "rows": rows,
        "note": (
            "Начальный капитал каждой книги 100 000 USD. Продажа по последней отметке "
            "с комиссией, включая все месяцы, с условными заменами в FLAT. "
            "Итог включает чистую выручку после ее получения"
        ),
    }


def study():
    cases = {}
    for case in feed.cases():
        key = case["id"]
        feed.require(key not in cases, "повтор пары в окне")
        cases[key] = statement(case)
    feed.require(
        cases.keys() == {f"{period}/{pair}" for period in feed.PERIODS for pair in feed.PAIRS},
        "неполный календарь пар",
    )
    level = cases["STRICT/H-M"]["levels"]["10"]["0"]
    primary = {"case": "STRICT/H-M", "fee_bp": 10, "slip_bp": 0, "status": level["status"]}
    for field in ("difference_usd", "change_usd", "reason"):
        if field in level:
            primary[field] = level[field]
    return {
        "cases": cases,
        "summary": {"primary": primary, "largest_shortcut_errors": _largest_errors(cases)},
        "panel": _panel(cases),
    }
