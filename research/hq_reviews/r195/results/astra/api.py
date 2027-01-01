"""Минимальные целые продажи по выпускам при полной поставке TEST"""

from r195 import feed


def _evaluate(s, sold, bp, deposit):
    """Проверка остатков и денежного равенства при заданных количествах"""
    feed.sells(s, sold)
    marks = s["marks"]
    turnover = sum(q * marks[k] for k, q in sold.items()) * feed.CENT
    cents = sum(q * feed.quote(marks[k], bp) for k, q in sold.items())
    fee = cents * feed.FEE_BP
    slippage = turnover - cents * feed.CENT
    nav = s["nav"] + deposit - slippage - fee
    held = [(n - sold.get(k, 0)) * marks[k] * feed.CENT for k, n in s["old"].items()]
    equity = sum(held)
    claim = cents * feed.CENT - fee
    feed.require(
        nav > 0 and nav == s["cash"] + deposit + sum(s["claims"].values()) + claim + equity,
        "денежное равенство",
    )
    return {
        "nav": nav,
        "fee": fee,
        "slippage": slippage,
        "turnover": turnover,
        "margin10_x10": nav - 10 * max(held, default=0),
        "margin80_x10": 8 * nav - 10 * equity,
    }


def repair(s, rule, bp, deposit=0):
    """Итерации считают только строгие увеличения вектора продаж от нуля"""
    feed.validate(s)
    feed.require(rule is not None, "нет правила", "UNKNOWN")
    feed.require(rule in feed.RULES, "правило")
    feed.band(bp)
    feed.require(feed.integer(deposit) % feed.CENT == 0, "шаг взноса")

    old = s["old"]
    forced = old.keys() - set(s["active"]) if rule == "exit" else set()
    unit = {k: s["marks"][k] * feed.CENT for k in sorted(old)}
    cost = {k: feed.cost(s["marks"][k], bp) for k in unit}
    capital = s["nav"] + deposit
    nav = capital
    sold = {}
    iterations = 0

    while True:
        needed = {}
        for k, value in unit.items():
            keep = 0 if k in forced else nav // (10 * value)
            if old[k] > keep:
                needed[k] = old[k] - keep
        if needed == sold:
            break
        sold = needed
        iterations += 1
        # Каждый раз вычитаем потери всего пакета из одной начальной суммы
        nav = capital - sum(q * cost[k] for k, q in sold.items())

    result = _evaluate(s, sold, bp, deposit)
    feed.require(result["nav"] == nav and result["margin10_x10"] >= 0, "лимит выпуска")
    feed.require(all(sold.get(k) == old[k] for k in forced), "выход")
    return {
        "status": "PASS" if result["margin80_x10"] >= 0 else "ISSUE_ONLY",
        "sells": sold,
        "iterations": iterations,
        **result,
    }


def _comparison(s, rule, bp):
    once = feed.once(s, rule)
    initial = _evaluate(s, once, bp, 0)
    final = repair(s, rule, bp)
    return {
        **final,
        "once_sells": once,
        "once_margin10_x10": initial["margin10_x10"],
        "once_margin80_x10": initial["margin80_x10"],
        "once_pass": initial["margin10_x10"] >= 0 and initial["margin80_x10"] >= 0,
    }


def _summary(rows):
    return {
        "cases": len(rows),
        "pass": sum(r["status"] == "PASS" for r in rows),
        "once_pass": sum(r["once_pass"] for r in rows),
        "no_sale": sum(not r["sells"] for r in rows),
        "same_vector": sum(r["sells"] == r["once_sells"] for r in rows),
        "max_iterations": max(r["iterations"] for r in rows),
    }


def study():
    cases, groups = {}, {}
    for key, s, rule, bp in feed.cases():
        result = _comparison(s, rule, bp)
        cases[key] = result
        groups.setdefault(f"{rule}/{bp}", []).append(result)
    return {
        "cases": cases,
        "summary": {
            **_summary(list(cases.values())),
            "by_rule_bp": {key: _summary(rows) for key, rows in groups.items()},
        },
    }
