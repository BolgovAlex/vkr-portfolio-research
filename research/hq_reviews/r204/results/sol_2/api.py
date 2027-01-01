from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r204 import feed


STAGES = ("n", "s", "g", "a", "q")
PARTS = ("execution", "initial", "gate_effect", "protection", "response")
UNKNOWN = "UNKNOWN"


def _sum_known(amounts):
    total = 0
    for amount in amounts:
        if amount is None:
            return None
        total += amount
    return total


def _value(shares, cents):
    if shares == 0 or cents == 0:
        return 0
    return shares * cents * feed.CENT if shares is not None and cents is not None else None


def _within(child, parent):
    return min(0, parent) <= child <= max(0, parent)


def _line(r, dividend, protected):
    h, t, n, s, g, a, q = (r.get(key) for key in ("h", "t", "n", "s", "g", "a", "q"))
    m, limit, price, fee, net, v = (r[key] for key in ("m", "limit", "price", "fee", "net", "v"))
    feed.require(
        all(type(x) is int for x in (h, t, n, s, g, q)) and min(h, t) >= 0
        and n == t - h and _within(s, n) and _within(g, s) and _within(q, g),
        "цепочка количества",
    )
    feed.require(s >= 0 or g == s, "очередь продаж")
    forced = g if s < 0 or q == g or protected is False else None
    if a is None:
        a = forced
    if a is not None:
        feed.require(
            type(a) is int and _within(a, g) and _within(q, a)
            and (forced is None or a == forced),
            "разрешенное количество",
        )
    feed.require(
        type(m) is int and m > 0 and (v is None or (type(v) is int and v > 0))
        and (not s or (type(limit) is int and limit > 0))
        and type(fee) is int and type(net) is int,
        "денежные поля выпуска",
    )
    if q:
        feed.require(
            type(price) is int and price > 0 and q * (price - limit) <= 0
            and fee == abs(q) * price * feed.FEE_BP
            and net == -q * price * feed.CENT - fee,
            "цена или комиссия исполнения",
        )
        price_gap = q * (price - m) * feed.CENT
    else:
        feed.require(price is None and fee == 0 and net == 0, "ответ без исполнения")
        price_gap = 0
    move = None if v is None else v - m
    execution = price_gap + fee
    stages = {"n": n, "s": s, "g": g, "a": a, "q": q}
    return {
        "h": h, "t": t, **stages, "m": m, "limit": limit, "price": price, "v": v,
        "signal_notional": {name: _value(shares, m) for name, shares in stages.items()},
        "held_end": h + q, "equity_start": _value(h, m), "equity_end": _value(h + q, v),
        "revaluation": _value(h + q, move), "target_revaluation": _value(t, move),
        "fee": fee, "net": net, "price_gap": price_gap,
        "buy_debit": -net if q > 0 else 0, "sale_receivable": net if q < 0 else 0,
        "earned": h * dividend, "execution": execution,
        "initial": _value(n - s, move), "gate_effect": _value(s - g, move),
        "protection": _value(None if a is None else g - a, move),
        "response": _value(None if a is None else a - q, move),
        "after_gate": _value(g - q, move),
        "total": _sum_known((execution, _value(n - q, move))),
    }


def _amounts(mapping):
    feed.require(all(type(v) is int and v >= 0 for v in mapping.values()), "денежные суммы")
    return sum(mapping.values())


def _account(c, rows):
    start, nav, cash, cash_end = (c[key] for key in ("start", "nav", "cash", "cash_end"))
    feed.require(all(type(v) is int and v >= 0 for v in (start, nav, cash, cash_end)), "капитал и касса")
    claims, claims_end = _amounts(c["claims"]), _amounts(c["claims_end"])
    credits = c["credits"]
    feed.require(
        credits.keys() <= c["claims"].keys() and all(type(v) is bool for v in credits.values()),
        "подтверждения зачисления",
    )
    credited = sum(c["claims"][key] for key, confirmed in credits.items() if confirmed)
    buy_debit = sum(r["buy_debit"] for r in rows.values())
    sale_receivable = sum(r["sale_receivable"] for r in rows.values())
    earned = sum(r["earned"] for r in rows.values())
    equity_start = sum(r["equity_start"] for r in rows.values())
    equity_end = _sum_known(r["equity_end"] for r in rows.values())
    feed.require(start == cash + claims + equity_start, "начальный NAV")
    feed.require(buy_debit <= cash, "доступная касса до зачисления")
    feed.require(cash_end == cash - buy_debit + credited, "конечная касса")
    feed.require(claims_end == claims - credited + earned + sale_receivable, "конечные требования")
    positions = c["positions"]
    feed.require(
        all(type(n) is int and n >= 0 for n in positions.values())
        and {k: n for k, n in positions.items() if n} ==
        {k: r["held_end"] for k, r in rows.items() if r["held_end"]},
        "конечные позиции",
    )
    if equity_end is not None:
        feed.require(nav == cash_end + claims_end + equity_end, "конечный NAV")
    return {
        "start": start, "nav": nav, "nav_change": nav - start,
        "equity_start": equity_start, "equity_end": equity_end,
        "cash_start": cash, "cash_after_purchases": cash - buy_debit, "cash_end": cash_end,
        "claims_start": claims, "claims_end": claims_end, "credited": credited,
        "buy_debit": buy_debit, "sale_receivable": sale_receivable, "earned": earned,
        "revaluation": _sum_known(r["revaluation"] for r in rows.values()),
        "fees": sum(r["fee"] for r in rows.values()),
    }


def _stages(rows):
    stages = {}
    buys = [r for r in rows.values() if r["n"] > 0]
    sells = [r for r in rows.values() if r["n"] < 0]
    for key in STAGES:
        stages[key] = {
            "buy_shares": _sum_known(r[key] for r in buys),
            "sell_shares": -sum(r[key] for r in sells),
            "buy_signal_notional": _sum_known(r["signal_notional"][key] for r in buys),
            "sell_signal_notional": -sum(r["signal_notional"][key] for r in sells),
        }
    return stages


def _sign(amount):
    if amount is None:
        return UNKNOWN
    return "POS" if amount > 0 else "NEG" if amount < 0 else "ZERO"


def bridge(c):
    """Ведомость закрытого шага, расчетный ориентир и вклады выпусков"""
    step, next_step, protected = c["step"], c["next_step"], c.get("protected")
    feed.require(type(step) is int and type(next_step) is int and step + 1 == next_step, "порядок шага")
    orders, approved, fills, sales = (c[key] for key in ("orders", "approved", "fills", "sales"))
    feed.require(
        orders.keys() == approved.keys() == fills.keys()
        and sales.keys() == {k for k, order in orders.items() if order["s"] < 0}
        and all(fills[key] == answer for key, answer in sales.items())
        and c["dividends"].keys() <= orders.keys(),
        "состав заявок или ответы на продажи",
    )
    _amounts(c["dividends"])
    rows = {
        r["security"]: _line(r, c["dividends"].get(r["security"], 0), protected)
        for r in feed.lines(c)
    }
    account = _account(c, rows)
    parts = {key: _sum_known(r[key] for r in rows.values()) for key in PARTS}
    total = _sum_known(r["total"] for r in rows.values())
    after_gate = _sum_known(r["after_gate"] for r in rows.values())
    target_revaluation = _sum_known(r["target_revaluation"] for r in rows.values())
    reference = _sum_known((account["start"], target_revaluation, account["earned"]))
    verified = total is not None and reference is not None and account["equity_end"] is not None
    if verified:
        feed.require(reference - account["nav"] == total, "сверка ценового ориентира")
    if account["revaluation"] is not None:
        feed.require(
            account["nav_change"] == account["revaluation"] + account["earned"] - parts["execution"],
            "изменение NAV",
        )
    if all(value is not None for value in parts.values()):
        feed.require(sum(parts.values()) == total, "разложение потери")
    relative = -total if total is not None else None
    change = account["nav_change"]
    capital = account["start"]
    amounts = {**parts, "total": total, "after_gate": after_gate, "nav_change": change}
    return {
        "id": c["id"], "model": c["model"], "queue": c["queue"],
        "step": step, "next_step": next_step, "gate": c["gate"], "protected": protected,
        **account, **parts, "reference": reference, "target_revaluation": target_revaluation,
        "total": total, "after_gate": after_gate, "relative_to_reference": relative,
        "bp": {key: str(feed.bp(value, capital)) if capital and value is not None else None
               for key, value in amounts.items()},
        "change_sign": _sign(change), "relative_sign": _sign(relative),
        "sign_difference": UNKNOWN if relative is None else ("YES" if _sign(change) != _sign(relative) else "NO"),
        "strict_opposition": UNKNOWN if relative is None else ("YES" if change * relative < 0 else "NO"),
        "reference_verified": verified,
        "status": "PASS" if verified and all(r["a"] is not None for r in rows.values()) else UNKNOWN,
        "breach10": c["breach10"], "breach80": c["breach80"],
        "stages": _stages(rows), "securities": rows,
    }


def _money(amount):
    if amount is None:
        return UNKNOWN
    text = f"{Decimal(amount) / feed.USD:,.6f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",") + " USD"


def _rate(value):
    if value is None:
        return UNKNOWN
    q = Fraction(value)
    return f"{Decimal(q.numerator) / Decimal(q.denominator):.3f}".replace(".", ",") + " б.п."


def render(result):
    """Владелец получает ведомость одного закрытого шага"""
    r = result
    lines = [
        f"{r['id']}, шаг {r['step']} - начальный NAV {_money(r['start'])}, "
        f"свободная касса {_money(r['cash_start'])}, прежние требования {_money(r['claims_start'])}",
        f"После продаж - проверка {r['gate']}, новая выручка к расчету {_money(r['sale_receivable'])}",
        f"Покупки - списано {_money(r['buy_debit'])}, осталось до зачислений {_money(r['cash_after_purchases'])}",
        f"Шаг {r['next_step']} - прежние зачисления {_money(r['credited'])}, "
        f"новые дивиденды по старым лотам {_money(r['earned'])}, "
        f"касса {_money(r['cash_end'])}, требования {_money(r['claims_end'])}",
        f"Конечный NAV {_money(r['nav'])}, изменение {_money(r['nav_change'])} ({_rate(r['bp']['nav_change'])})",
        f"Ценовой ориентир {_money(r['reference'])}, потеря {_money(r['total'])} ({_rate(r['bp']['total'])})",
        f"Исполнение {_money(r['execution'])}, исходное сокращение {_money(r['initial'])}, "
        f"проверка после продаж {_money(r['gate_effect'])}, защита {_money(r['protection'])}, "
        f"ответ на очередь {_money(r['response'])}",
    ]
    if r["protection"] is None or r["response"] is None:
        lines.append(f"Защита и ответ вместе {_money(r['after_gate'])}")
    if "vs_full" in r:
        effects = r["vs_full"]
        lines.append(
            f"Разница NAV с full {_money(effects['nav_delta'])}, "
            f"вклад защиты {_money(effects['protection'])}, вклад ответа {_money(effects['response'])}"
        )
    lines.extend((
        f"Превышения на закрытии - 10% {'да' if r['breach10'] else 'нет'}, "
        f"80% {'да' if r['breach80'] else 'нет'}, статус ведомости {r['status']}",
        "Количество по выпускам - цель от текущей позиции / заявка / после продаж / разрешено / исполнено",
    ))
    for name, row in r["securities"].items():
        quantities = " / ".join(str(row[key]) if row[key] is not None else UNKNOWN for key in STAGES)
        lines.append(f"{name} {quantities}, вклад в потерю {_money(row['total'])}")
    return "\n".join(lines)


def _counts(rows):
    return {
        "cases": len(rows),
        "reference_verified": sum(r["reference_verified"] for r in rows),
        "lines": sum(len(r["securities"]) for r in rows),
        "sign_difference": dict(Counter(r["sign_difference"] for r in rows)),
        "strict_opposition": dict(Counter(r["strict_opposition"] for r in rows)),
        "breach10": sum(r["breach10"] for r in rows),
        "breach80": sum(r["breach80"] for r in rows),
    }


def _against_full(result, full):
    feed.require(result["reference"] == full["reference"], "один ориентир внутри метода")
    delta = result["nav"] - full["nav"]
    effects = {
        key: full[key] - result[key] if full[key] is not None and result[key] is not None else None
        for key in PARTS
    }
    known = _sum_known(effects.values())
    if known is not None:
        feed.require(delta == known, "разность с полным ответом")
    return {"nav_delta": delta, **effects}


def study():
    cases = {c["id"]: bridge(c) for c in feed.cases()}
    by_model = {}
    for model in feed.MODELS:
        full = cases[f"{model}/full"]
        rows = [cases[f"{model}/{mode}"] for mode in feed.MODES]
        for r in rows:
            r["vs_full"] = _against_full(r, full)
        guard, half, none = (cases[f"{model}/{mode}"] for mode in ("guard", "guard_half", "guard_none"))
        feed.require(guard["queue"] == half["queue"] == none["queue"], "одна защищенная очередь")
        totals = [r["total"] for r in (guard, half, none)]
        switch = UNKNOWN if None in totals else ("YES" if any(totals[0] * x < 0 for x in totals[1:]) else "NO")
        by_model[model] = {
            **_counts(rows),
            "guard_totals": dict(zip(("guard", "guard_half", "guard_none"), totals, strict=True)),
            "guard_strict_reversal": switch,
        }
    return {"cases": cases, "summary": {"all": _counts(list(cases.values())), "by_model": by_model}}
