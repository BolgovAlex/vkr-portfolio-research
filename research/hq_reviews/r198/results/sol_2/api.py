from fractions import Fraction

from r198 import feed


def _close_parts(s, stage, credited, earned):
    trades = feed.trades(s, stage)
    held = feed.positions(s, stage)
    before_credit = s["cash"] + sum(row["net"] for row in trades.values() if row["qty"] > 0)
    cash = before_credit + credited
    old_claims = sum(s["claims"].values()) - credited
    pending_sales = sum(row["net"] for row in trades.values() if row["qty"] < 0)
    claims = old_claims + earned + pending_sales
    equity_mark = sum(q * s["marks"][name] * feed.CENT for name, q in held.items())
    equity_close = sum(q * s["next"]["marks"][name] * feed.CENT for name, q in held.items())
    return {
        "before_credit": before_credit,
        "cash": cash,
        "old_claims": old_claims,
        "earned_claims": earned,
        "pending_sales": pending_sales,
        "claims": claims,
        "equity_mark": equity_mark,
        "equity_close": equity_close,
        "repricing": equity_close - equity_mark,
    }


def _components(s, trades):
    rows = {}
    for name, line in sorted(trades.items()):
        qty = line["qty"]
        mark = s["marks"][name]
        close = s["next"]["marks"][name]
        gross = qty * (close - mark) * feed.CENT
        slippage = qty * (line["price"] - mark) * feed.CENT
        net = qty * close * feed.CENT + line["net"]
        if net != gross - slippage - line["fee"]:
            raise ValueError("STOP")
        rows[name] = {
            "qty": qty,
            "gross": gross,
            "slippage": slippage,
            "fee": line["fee"],
            "net": net,
        }
    return rows


def _offset(by_name):
    gains = [name for name, value in by_name.items() if value > 0]
    losses = [name for name, value in by_name.items() if value < 0]
    positive = sum(by_name[name] for name in gains)
    negative = -sum(by_name[name] for name in losses)
    absolute = positive + negative
    cancelled = 2 * min(positive, negative)
    best = max(gains, key=by_name.__getitem__, default=None)
    worst = min(losses, key=by_name.__getitem__, default=None)
    return {
        "gains": positive,
        "losses": negative,
        "absolute": absolute,
        "cancelled": cancelled,
        "fraction": feed.ratio(Fraction(cancelled, absolute)) if absolute else None,
        "reason": None if absolute else "ALL_ZERO" if by_name else "NO_TRADES",
        "largest_gain": {"name": best, "net": by_name[best]} if best is not None else None,
        "largest_gain_reason": "NO_POSITIVE_CONTRIBUTION" if best is None else None,
        "largest_loss": {"name": worst, "net": by_name[worst]} if worst is not None else None,
        "largest_loss_reason": "NO_NEGATIVE_CONTRIBUTION" if worst is None else None,
    }


def bridge(s):
    """Сводит закрытие трех вариантов и независимый вклад исполнений"""
    try:
        feed.validate(s)
    except ValueError as exc:
        kind, _, reason = str(exc).partition(" ")
        if kind == "UNKNOWN":
            return {
                "status": "UNKNOWN",
                "reason": reason,
                "nav": None,
                "sales_delta": None,
                "buys_delta": None,
                "net": None,
                "by_name": None,
                "residual": None,
            }
        raise ValueError("STOP") from None

    credited = sum(s["claims"][key] for key, paid in s["credits"].items() if paid)
    earned = sum(q * s["dividends"][name] for name, q in s["old"].items())
    stages = {stage: _close_parts(s, stage, credited, earned) for stage in feed.STAGES}
    nav = {stage: row["cash"] + row["claims"] + row["equity_close"] for stage, row in stages.items()}
    sales_delta = nav["SALES"] - nav["HOLD"]
    buys_delta = nav["DONE"] - nav["SALES"]
    net = nav["DONE"] - nav["HOLD"]
    hold_delta = nav["HOLD"] - s["nav"]
    rows = _components(s, feed.trades(s, "DONE"))
    by_name = {name: row["net"] for name, row in rows.items()}
    residual = net - sum(by_name.values())
    if (
        residual
        or sales_delta != sum(by_name[name] for name in s["sales"])
        or buys_delta != sum(by_name[name] for name in s["buys"])
        or hold_delta != stages["HOLD"]["repricing"] + earned
    ):
        raise ValueError("STOP")

    if s["sales"] and s["buys"]:
        sides = "BOTH"
    elif s["sales"]:
        sides = "SALES_ONLY"
    elif s["buys"]:
        sides = "BUYS_ONLY"
    else:
        sides = "NONE"
    return {
        "status": "PASS",
        "nav": nav,
        "sales_delta": sales_delta,
        "buys_delta": buys_delta,
        "net": net,
        "by_name": by_name,
        "residual": residual,
        "stages": stages,
        "opening_nav": s["nav"],
        "hold_delta": hold_delta,
        "account_delta": nav["DONE"] - s["nav"],
        "credited": credited,
        "earned": earned,
        "gross": sum(row["gross"] for row in rows.values()),
        "slippage": sum(row["slippage"] for row in rows.values()),
        "fee": sum(row["fee"] for row in rows.values()),
        "components": rows,
        "sides": sides,
        "offset": _offset(by_name),
    }


def _usd(value, signed=False):
    sign = "-" if value < 0 else "+" if signed and value > 0 else ""
    units, micros = divmod(abs(value), feed.USD)
    units_text = f"{units:,}".replace(",", " ")
    digits = f"{micros:06d}".rstrip("0").ljust(2, "0")
    return f"{sign}{units_text},{digits} USD"


def describe(report):
    """Объясняет владельцу счета три оценки и разницу со старым составом"""
    if not isinstance(report, dict):
        raise ValueError("STOP")
    if report.get("status") == "UNKNOWN":
        return "Не хватает сведений для оценки вклада сделок"
    nav = report.get("nav")
    fields = ("sales_delta", "buys_delta", "net", "hold_delta", "account_delta")
    if (
        report.get("status") != "PASS"
        or not isinstance(nav, dict)
        or any(type(nav.get(stage)) is not int for stage in feed.STAGES)
        or any(type(report.get(key)) is not int for key in fields)
        or not isinstance(report.get("by_name"), dict)
    ):
        raise ValueError("STOP")

    if not report["by_name"]:
        return (f"Исполненных сделок нет. Капитал на закрытии {_usd(nav['HOLD'])}. "
                f"Изменение за шаг {_usd(report['hold_delta'], signed=True)}")

    text = (
        f"При удержании капитал на закрытии {_usd(nav['HOLD'])}, после продаж "
        f"{_usd(nav['SALES'])}, после всех сделок {_usd(nav['DONE'])}. "
        f"Вклад продаж {_usd(report['sales_delta'], signed=True)}, покупок "
        f"{_usd(report['buys_delta'], signed=True)}, вместе {_usd(report['net'], signed=True)}. "
        f"Изменение за шаг при удержании {_usd(report['hold_delta'], signed=True)}, "
        f"после сделок {_usd(report['account_delta'], signed=True)}"
    )
    offset = report.get("offset")
    if isinstance(offset, dict) and offset.get("cancelled"):
        pct_value = round(Fraction(offset["fraction"]) * 10000)
        whole, hundredths = divmod(pct_value, 100)
        text += f". Встречные вклады погасили {whole},{hundredths:02d}% суммы их модулей"
    elif isinstance(offset, dict) and offset.get("reason") == "ALL_ZERO":
        text += ". Вклад по каждому исполненному выпуску равен нулю"
    return text


def study():
    cases = {key: bridge(s) for key, s in feed.cases()}
    known = [row for row in cases.values() if row["status"] == "PASS"]
    return {
        "cases": cases,
        "summary": {
            "n_cases": len(cases),
            "unknown": len(cases) - len(known),
            "positive": sum(row["net"] > 0 for row in known),
            "zero": sum(row["net"] == 0 for row in known),
            "negative": sum(row["net"] < 0 for row in known),
            "example_b_full": describe(cases["B/full"]),
        },
    }
