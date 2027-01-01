"""Разделение ограничений очереди и статуса закрытого счета TEST"""

from collections import Counter
from fractions import Fraction

from r204 import feed


DEN = 10_000
RADIUS = 100
PARTS = ("initial", "gate_effect", "protection")


def _risk(values, cash, claims):
    equity = sum(values.values())
    nav = cash + claims + equity
    largest = max(values.values(), default=0)
    margin10, margin80 = nav - 10 * largest, 8 * nav - 10 * equity
    stress10 = DEN * margin10 - RADIUS * (equity + 8 * largest)
    stress80 = DEN * margin80 - 2 * RADIUS * equity
    funded = cash >= 0 and nav > 0
    return dict(
        nav=nav, equity=equity, cash=cash, claims=claims,
        margin10_x10=margin10, margin80_x10=margin80,
        breach10=margin10 < 0, breach80=margin80 < 0,
        breach_issues=sorted(name for name, value in values.items() if 10 * value > nav),
        leaders=sorted(name for name, value in values.items() if value == largest and value > 0),
        admissible=funded and min(margin10, margin80) >= 0,
        stress10_scaled=stress10, stress80_scaled=stress80,
        stress_ok=funded and min(stress10, stress80) >= 0,
    )


def _quantities(order, approved):
    h, t, n, s, m = (order[key] for key in ("h", "t", "n", "s", "m"))
    feed.require(
        all(type(x) is int for x in (h, t, n, s, m)) and min(h, t) >= 0 and m > 0
        and n == t - h and min(0, n) <= s <= max(0, n),
        "цель или исходная заявка",
    )
    g, a = approved["g"], approved.get("a")
    if s < 0 or g == 0:
        if a is None:
            a = s if s < 0 else 0
    feed.require(
        type(g) is int and (a is None or type(a) is int)
        and (g == a == s if s < 0 else 0 <= g <= s and (a is None or 0 <= a <= g)),
        "очередь",
    )
    limit = order["limit"]
    feed.require(
        not s or (type(limit) is int and limit > 0 and (s < 0 or limit >= m)),
        "лимит заявки",
    )
    return g, a


def _fill(fill, amount, limit):
    q, price, fee, net = (fill[key] for key in ("q", "price", "fee", "net"))
    feed.require(type(q) is int and min(0, amount) <= q <= max(0, amount), "объем ответа")
    feed.require(type(fee) is int and type(net) is int, "денежные единицы ответа")
    if not q:
        feed.require(price is None and fee == net == 0, "нулевой ответ")
    else:
        feed.require(
            type(price) is int and price > 0 and q * (price - limit) <= 0
            and fee == abs(q) * price * feed.FEE_BP
            and net == -q * price * feed.CENT - fee,
            "цена или сумма ответа",
        )
    return q, net


def _removal(quantities, values, from_reserve=None, to_reserve=None):
    if any(q is None for q in quantities.values()):
        return None
    return {
        "shares": sum(abs(q) for q in quantities.values()),
        "notional": sum(abs(q) * values[k] for k, q in quantities.items()),
        "by_security": {k: q for k, q in quantities.items() if q},
        "reserve_released": None if from_reserve is None or to_reserve is None else from_reserve - to_reserve,
    }


def _projection(values, cash, claims, buys, limits, marks):
    if any(q is None for q in buys.values()):
        return None, None
    reserve = sum(q * limits[k] * (feed.CENT + feed.FEE_BP) for k, q in buys.items() if q)
    marked = {k: values[k] + buys[k] * marks[k] for k in values}
    return reserve, _risk(marked, cash - reserve, claims)


def _violations(risk):
    return [label for label, breached in (
        ("CASH", risk["cash"] < 0), ("LIMIT_10", risk["breach10"]), ("LIMIT_80", risk["breach80"]),
    ) if breached]


def budget(p, g):
    """Резерв трех очередей по лимитам, до ответа на покупку"""
    orders, approved, sales = p["orders"], g["approved"], g["sales"]
    feed.require(p["model"] == g["model"] and orders.keys() == approved.keys(), "связь плана и очереди")
    feed.require(set(sales) == {k for k, row in orders.items() if row["s"] < 0}, "ответы продаж")
    marks = {k: row["m"] * feed.CENT for k, row in orders.items()}
    limits = {k: row["limit"] for k, row in orders.items()}
    cash, claims_start = p["cash"], sum(p["claims"].values())
    claims = claims_start
    initial, allowed, guarded, after_sales = {}, {}, {}, {}
    removed_gate, removed_protection, removed_initial = {}, {}, {}
    for k, row in orders.items():
        g_qty, a_qty = _quantities(row, approved[k])
        sold, proceeds = _fill(sales[k], row["s"], limits[k]) if k in sales else (0, 0)
        claims += proceeds
        after_sales[k] = (row["h"] + sold) * marks[k]
        initial[k], allowed[k] = max(0, row["s"]), max(0, g_qty)
        guarded[k] = max(0, a_qty) if a_qty is not None else None
        removed_initial[k] = row["n"] - row["s"]
        removed_gate[k] = row["s"] - g_qty
        removed_protection[k] = g_qty - a_qty if a_qty is not None else None

    feed.require(
        cash >= 0 and p["start"] > 0
        and p["start"] == cash + claims_start + sum(row["h"] * marks[k] for k, row in orders.items()),
        "начальный капитал",
    )
    at_sales = _risk(after_sales, cash, claims)
    reserve_s, at_initial = _projection(after_sales, cash, claims, initial, limits, marks)
    reserve_g, at_gate = _projection(after_sales, cash, claims, allowed, limits, marks)
    reserve_a, at_protection = _projection(after_sales, cash, claims, guarded, limits, marks)

    cut_g = _removal(removed_gate, marks, reserve_s, reserve_g)
    cut_a = _removal(removed_protection, marks, reserve_g, reserve_a)
    gate, protected = g["gate"], g.get("protected")
    feed.require(protected is None or type(protected) is bool, "метка защиты")
    if gate == "BREACH":
        feed.require(not at_sales["admissible"] and reserve_g == 0, "запрет после продаж")
    elif gate in ("FULL", "CUT"):
        feed.require(
            at_gate["admissible"] and (cut_g["shares"] == 0) == (gate == "FULL"),
            "проверка после продаж",
        )
    else:
        raise ValueError("STOP статус проверки после продаж")

    if protected is True and at_protection is not None:
        feed.require(at_protection["stress_ok"], "защита очереди при 1%")
    if protected is False and cut_a is not None:
        feed.require(not cut_a["shares"], "незаявленная защита")

    return dict(
        status="PASS" if cut_a is not None and type(protected) is bool else "UNKNOWN",
        gate=gate, protected=protected, cash=cash, claims_after_sales=claims,
        reserve_initial=reserve_s, reserve_gate=reserve_g, reserve_protected=reserve_a,
        slack_initial=cash - reserve_s, slack_gate=cash - reserve_g,
        slack_protected=None if reserve_a is None else cash - reserve_a,
        initial_cut=_removal(removed_initial, marks), gate_cut=cut_g, protection_cut=cut_a,
        gate_reason=_violations(at_sales if gate == "BREACH" else at_initial) if gate != "FULL" else [],
        protection_reason=(
            "UNKNOWN" if cut_a is None or protected is None else
            "NOT_APPLIED" if not protected else
            "RADIUS_100_BP" if cut_a["shares"] else "NO_CUT"
        ),
        postsale_risk=at_sales, initial_at_limits=at_initial,
        gate_at_limits=at_gate, protected_at_limits=at_protection if protected is True else None,
    )


def _impact(quantity, m, v):
    if quantity == 0 or v == m:
        return 0
    if quantity is None or v is None:
        return None
    return quantity * (v - m) * feed.CENT


def _constraints(c, saved_budget):
    cash_after = c["cash"]
    claims_after = sum(c["claims"].values())
    lines, settled, close_values, at_marks = {}, {}, {}, {}
    outside, unmarked = [], []
    for row in feed.lines(c):
        k, n, s, m, v = (row[name] for name in ("security", "n", "s", "m", "v"))
        g, a = _quantities(row, row)
        q, net = _fill(row, g if a is None else a, row["limit"])
        feed.require(v is None or (type(v) is int and v > 0), "отметка закрытия")
        qty = row["h"] + q
        if qty:
            settled[k] = qty
            if v is None:
                unmarked.append(k)
            else:
                close_values[k] = qty * v * feed.CENT
                if abs(v - m) * DEN > RADIUS * m:
                    outside.append(k)
        at_marks[k] = qty * m * feed.CENT
        if q < 0:
            claims_after += net
        elif q > 0:
            cash_after += net
        lines[k] = dict(
            n=n, s=s, g=g, a=a, q=q, m=m, v=v,
            initial=_impact(n - s, m, v), gate_effect=_impact(s - g, m, v),
            protection=_impact(None if a is None else g - a, m, v),
        )

    feed.require(
        cash_after >= 0 and settled == {k: q for k, q in c["positions"].items() if q},
        "счет после ответа",
    )
    at_fill = _risk(at_marks, cash_after, claims_after)
    at_close = None
    if not unmarked:
        at_close = _risk(close_values, c["cash_end"], sum(c["claims_end"].values()))
        feed.require(
            at_close["nav"] == c["nav"]
            and at_close["breach10"] == c["breach10"] and at_close["breach80"] == c["breach80"],
            "счет закрытия",
        )

    within = False if outside else None if unmarked else True
    guarantee = None
    if saved_budget["protected_at_limits"] is not None:
        feed.require(at_fill["stress_ok"], "защита при подтвержденном исполнении")
        guarantee = "OUTSIDE" if within is False else "UNKNOWN" if within is None else "WITHIN"
        if within:
            feed.require(
                at_close["cash"] + at_close["claims"] >= cash_after + claims_after,
                "права и деньги после исполнения",
            )
            feed.require(at_close["admissible"], "защита на закрытии внутри радиуса")
    elif saved_budget["protected"] is not False:
        guarantee = "UNKNOWN"

    totals = {}
    for part in PARTS:
        values = [row[part] for row in lines.values()]
        totals[part] = None if None in values else sum(values)

    return dict(
        totals, model=c["model"], queue=c["queue"], gate=c["gate"], protected=saved_budget["protected"],
        status="UNKNOWN" if None in totals.values() or at_close is None or guarantee == "UNKNOWN" else "PASS",
        bp={key: str(feed.bp(value, c["start"])) if value is not None else None for key, value in totals.items()},
        margin10_x10=at_close["margin10_x10"] if at_close is not None else None,
        margin80_x10=at_close["margin80_x10"] if at_close is not None else None,
        breach10=at_close["breach10"] if at_close is not None else None,
        breach80=at_close["breach80"] if at_close is not None else None,
        within_radius=within, outside=outside, unmarked=unmarked, guarantee=guarantee,
        at_fill=at_fill, at_close=at_close, lines=lines,
    )


def constraints(c):
    """Оценить сокращение и проверить ограничения на закрытии"""
    return _constraints(c, budget(c, c))


def _summary(rows):
    protected = [row for row in rows if row["protected"] is True]
    coverage = Counter(row["guarantee"] for row in protected)
    return dict(
        n=len(rows), protected=len(protected),
        gate_breach=sum(row["gate"] == "BREACH" for row in rows),
        close_breach10=sum(row["breach10"] is True for row in rows),
        close_breach80=sum(row["breach80"] is True for row in rows),
        protected_breach10=sum(row["breach10"] is True for row in protected),
        protected_breach80=sum(row["breach80"] is True for row in protected),
        protected_coverage={label: coverage[label] for label in ("WITHIN", "OUTSIDE", "UNKNOWN")},
    )


def study():
    """Открыть планы и очереди до ответов и оценок закрытия"""
    plans, queues = feed.plans(), feed.queues()
    budgets = {key: budget(plans[row["model"]], row) for key, row in sorted(queues.items())}
    replies, endings = feed.responses(), feed.endings()
    feed.require(len(plans) == 3 and len(queues) == 12 and len(replies) == 18 and replies.keys() == endings.keys(),
                 "панель")
    cases = {}
    for key, reply in sorted(replies.items()):
        queue = queues[reply["queue"]]
        c = feed.combine(plans[queue["model"]], queue, reply, endings[key])
        feed.require(c["id"] == key, "ключ")
        cases[key] = _constraints(c, budgets[c["queue"]])

    rows = list(cases.values())
    return {
        "cases": cases,
        "budgets": budgets,
        "summary": {
            "overall": _summary(rows),
            "by_model": {model: _summary([row for row in rows if row["model"] == model]) for model in feed.MODELS},
        },
    }
