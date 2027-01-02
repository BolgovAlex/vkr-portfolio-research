from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r210 import feed


UNKNOWN = "UNKNOWN"
FEE_BP = 3
PROTECTED = (("guard", "полный"), ("guard_half", "половинный"), ("guard_none", "нулевой"))


def _sum_known(values):
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _within(child, parent):
    return min(0, parent) <= child <= max(0, parent)


def _response(a, q):
    if a is None:
        return UNKNOWN
    if a == 0:
        return "NO_ORDER"
    if q == 0:
        return "ZERO"
    return "FULL" if q == a else "PARTIAL"


def _asset(o, approved, fill, mark, dividend):
    h, t, n, s, m, limit = (o[key] for key in ("h", "t", "n", "s", "m", "limit"))
    g, a = approved["g"], approved.get("a")
    q, price, fee, net = (fill[key] for key in ("q", "price", "fee", "net"))
    feed.require(
        all(type(x) is int for x in (h, t, n, s, g, q)) and min(h, t) >= 0
        and t - h == n and _within(s, n) and _within(g, s) and _within(q, g),
        "цепочка количества",
    )
    if a is not None:
        feed.require(type(a) is int and _within(a, g) and _within(q, a), "разрешенное количество")
    if s < 0:
        feed.require(g == s and a in (s, None), "очередь продаж")
    feed.require(
        type(m) is int and m > 0 and (not s or (type(limit) is int and limit > 0))
        and (mark is None or (type(mark) is int and mark > 0))
        and type(fee) is int and fee >= 0 and type(net) is int,
        "денежные поля выпуска",
    )
    if q == 0:
        feed.require(price is None and (fee, net) == (0, 0), "нулевой ответ")
        gap = 0
    else:
        feed.require(q * net < 0, "знак денег исполнения")
        if price is None:
            gap = None
        else:
            feed.require(
                type(price) is int and price > 0 and q * (price - limit) <= 0
                and fee == abs(q) * price * FEE_BP and net == -q * price * feed.CENT - fee,
                "цена или комиссия исполнения",
            )
            gap = q * (price - m) * feed.CENT
    closing = h + q
    opening_value = h * m * feed.CENT
    closing_value = 0 if closing == 0 else None if mark is None else closing * mark * feed.CENT
    movement = None if closing_value is None else closing_value - closing * m * feed.CENT
    earned = h * dividend
    return {
        "h": h, "t": t, "n": n, "s": s, "g": g, "a": a, "q": q, "l": closing,
        "initial_cut": n - s, "gate_cut": s - g,
        "protection_cut": None if a is None else g - a,
        "unfilled": None if a is None else a - q,
        "response": _response(a, q), "m": m, "limit": limit, "price": price, "mark": mark,
        "fee": fee, "net": net, "gap": gap, "movement": movement, "earned": earned,
        "buy_debit": -net if q > 0 else 0, "sale_net": net if q < 0 else 0,
        "opening_value": opening_value, "closing_value": closing_value,
        "change": None if movement is None or gap is None else movement - gap - fee + earned,
    }


def _amounts(mapping):
    feed.require(all(type(v) is int and v >= 0 for v in mapping.values()), "суммы требований или выплат")
    return sum(mapping.values())


def _account(c, assets):
    start, nav, cash, cash_end = (c[key] for key in ("start", "nav", "cash", "cash_end"))
    feed.require(all(type(v) is int and v >= 0 for v in (start, nav, cash, cash_end)), "капитал и касса")
    credits, old = c["credits"], c["claims"]
    feed.require(
        credits.keys() <= old.keys() and all(type(value) is bool for value in credits.values()),
        "подтверждения зачисления",
    )
    rights_start, rights_end = _amounts(old), _amounts(c["claims_end"])
    credited = sum(old[key] for key, confirmed in credits.items() if confirmed)
    buy_debit, sale_net, earned = (sum(r[key] for r in assets.values()) for key in ("buy_debit", "sale_net", "earned"))
    equity_end = _sum_known(r["closing_value"] for r in assets.values())
    feed.require(start == cash + rights_start + sum(r["opening_value"] for r in assets.values()), "начальный NAV")
    feed.require(buy_debit <= cash, "касса до зачисления")
    after_buys = cash - buy_debit
    feed.require(after_buys + credited == cash_end, "конечная касса")
    old_remaining = rights_start - credited
    feed.require(rights_end == old_remaining + sale_net + earned, "конечные требования")
    positions = c["positions"]
    feed.require(
        all(type(q) is int and q >= 0 for q in positions.values())
        and {k: q for k, q in positions.items() if q} ==
        {k: r["l"] for k, r in assets.items() if r["l"]},
        "конечные акции",
    )
    if equity_end is not None:
        feed.require(nav == cash_end + rights_end + equity_end, "конечный NAV")
    return {
        "start": start, "nav": nav, "change": nav - start,
        "cash_start": cash, "after_buys": after_buys, "cash_end": cash_end,
        "buy_debit": buy_debit, "sale_net": sale_net,
        "rights_start": rights_start, "credited": credited, "old_rights_remaining": old_remaining,
        "rights_end": rights_end, "earned": earned, "equity_end": equity_end,
    }


def _risk(c, account, assets):
    nav, equity = account["nav"], account["equity_end"]
    breach10, breach80 = c["breach10"], c["breach80"]
    feed.require(type(breach10) is bool and type(breach80) is bool, "признаки превышения")
    if equity is None or not nav:
        return {
            "breach10": breach10, "breach80": breach80,
            "equity_bp": None, "max_issue_bp": None, "max_issue": None, "risk_verified": False,
        }
    largest = max(assets, key=lambda key: assets[key]["closing_value"], default=None)
    max_value = assets[largest]["closing_value"] if largest is not None else 0
    feed.require((10 * max_value > nav) == breach10 and (10 * equity > 8 * nav) == breach80, "лимиты на закрытии")
    return {
        "breach10": breach10, "breach80": breach80,
        "equity_bp": str(Fraction(equity * 10000, nav)), "max_issue_bp": str(Fraction(max_value * 10000, nav)),
        "max_issue": largest if max_value else None, "risk_verified": True,
    }


def trial(c):
    """Заявка, ответ, касса и конечный счет одного сохраненного шага TEST"""
    step, next_step = c["step"], c["next_step"]
    feed.require(type(step) is int and type(next_step) is int and step + 1 == next_step, "порядок шага")
    orders, approved, fills = c["orders"], c["approved"], c["fills"]
    sales, dividends = c["sales"], c["dividends"]
    feed.require(
        orders.keys() == approved.keys() == fills.keys()
        and sales.keys() == {key for key, o in orders.items() if o["s"] < 0}
        and all(fills[key] == answer for key, answer in sales.items())
        and dividends.keys() <= orders.keys(), "состав заявок или ответы на продажи",
    )
    _amounts(dividends)
    assets = {
        key: _asset(o, approved[key], fills[key], c["marks"].get(key), dividends.get(key, 0))
        for key, o in sorted(orders.items())
    }
    account = _account(c, assets)
    parts = {k: _sum_known(row[k] for row in assets.values()) for k in ("fee", "gap", "movement")}
    computed = _sum_known(row["change"] for row in assets.values())
    if computed is not None:
        feed.require(computed == account["change"], "разложение NAV")
    risk = _risk(c, account, assets)
    return {
        "id": c["id"], "model": c["model"], "step": step, "next_step": next_step,
        "gate": c["gate"], "queue": c["queue"], "protected": c.get("protected"),
        **account, **parts, **risk,
        "bought": sum(max(0, x["q"]) for x in assets.values()),
        "sold": sum(max(0, -x["q"]) for x in assets.values()),
        "status": "PASS" if computed is not None and risk["risk_verified"]
        and all(row["a"] is not None for row in assets.values()) else UNKNOWN,
        "assets": assets,
    }


def _comparison(full, lower):
    return {
        "id": lower["id"], "baseline_id": full["id"],
        "bought_less": full["bought"] - lower["bought"],
        "nav_delta": lower["nav"] - full["nav"],
        "cash_delta": lower["cash_end"] - full["cash_end"],
        "rights_delta": lower["rights_end"] - full["rights_end"],
        "fee_delta": lower["fee"] - full["fee"],
        "gap_delta": lower["gap"] - full["gap"] if None not in (lower["gap"], full["gap"]) else None,
        "movement_delta": lower["movement"] - full["movement"]
        if None not in (lower["movement"], full["movement"]) else None,
        "earned_delta": lower["earned"] - full["earned"],
        "full_breach10": full["breach10"], "breach10": lower["breach10"],
        "full_breach80": full["breach80"], "breach80": lower["breach80"],
    }


def _shown(amount):
    value = f"{Decimal(amount) / feed.USD:,.2f}"
    return value.replace(",", " ").replace(".", ",")


def _panel(cases, improvement):
    rows = []
    for model in feed.BOOKS:
        for mode, name in PROTECTED:
            r = cases[f"{model}/{mode}"]
            breach = [("да" if r[k] else "нет") if r["risk_verified"] else UNKNOWN for k in ("breach10", "breach80")]
            rows.append([
                f"{model}, {name}", str(r["bought"]), _shown(r["cash_end"]), _shown(r["rights_end"]),
                _shown(r["nav"]), " / ".join(breach),
            ])
    if improvement is None:
        answer = "На шаге 72 меньшие ответы не увеличили NAV"
    else:
        model, mode = improvement["id"].split("/")
        answer = (
            f"На шаге 72 у {model} {dict(PROTECTED)[mode]} ответ дал NAV выше полного "
            f"на {_shown(improvement['nav_delta'])} USD"
        )
    return {
        "title": "Что меняется при неполном ответе на защищенные покупки",
        "answer": answer,
        "columns": ["Метод и ответ", "Куплено, акций", "Касса, USD", "Требования, USD", "NAV, USD", "Выше 10% / 80%"],
        "rows": rows,
        "note": "Доли на закрытии от NAV, 10% на один выпуск и 80% на все акции. "
                "В требованиях выручка к расчету и невыплаченные права. Вымышленный шаг TEST",
    }


def study():
    examples = feed.examples()
    source = {c["id"]: c for c in examples}
    expected = {f"{m}/{k}" for m in feed.BOOKS for k in ("full", "half", "none", *(k for k, _ in PROTECTED))}
    feed.require(len(examples) == 18 and source.keys() == expected, "набор примеров TEST")
    cases = {key: trial(c) for key, c in sorted(source.items())}
    comparisons = {}
    controls = ("orders", "approved", "sales", "marks", "dividends", "credits", "cash", "claims", "start", "queue")
    for model in feed.BOOKS:
        full_key = f"{model}/guard"
        full = cases[full_key]
        for (mode, _), divisor in zip(PROTECTED[1:], (2, None), strict=True):
            key = f"{model}/{mode}"
            feed.require(
                all(source[full_key][k] == source[key][k] for k in controls),
                "одна защищенная очередь",
            )
            for security, row in full["assets"].items():
                if row["a"] is not None and row["a"] > 0:
                    quantity = row["a"] // divisor if divisor is not None else 0
                    feed.require(row["q"] == row["a"] and cases[key]["assets"][security]["q"] == quantity,
                                 "сохраненные ответы на защищенную очередь")
            comparisons[key] = _comparison(full, cases[key])
    improvement = max(
        (r for r in comparisons.values() if r["nav_delta"] > 0 and r["bought_less"] > 0),
        key=lambda r: r["nav_delta"], default=None,
    )
    return {
        "cases": cases,
        "summary": {
            "examples": len(cases),
            "responses": dict(Counter(x["response"] for r in cases.values() for x in r["assets"].values())),
            "breach10": sum(r["breach10"] for r in cases.values()),
            "breach80": sum(r["breach80"] for r in cases.values()),
            "protected_vs_full": comparisons, "largest_improvement": improvement,
        },
        "panel": _panel(cases, improvement),
    }
