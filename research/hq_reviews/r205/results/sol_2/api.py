from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r205 import feed


PRIMARY_BUDGET = 100
UNKNOWN = "UNKNOWN"
WITHIN, OUTSIDE, REJECTED = "WITHIN", "OUTSIDE", "REJECTED"


def _ratio(numerator, denominator):
    return str(Fraction(numerator, denominator)) if denominator else None


def _ticket_order(o, budget):
    bound = feed.boundary(o, budget)
    return {
        "sent": o["sent"], "m": o["m"], "limit": o["limit"], "bound": bound,
        "reserve": feed.reserve(o, bound),
        "ticket_status": "BLOCK" if bound is None else "READY",
        "bound_rate_bp": str(feed.rate(o, bound)) if bound is not None else None,
        "sent_weight": abs(o["sent"]) * o["m"] * feed.CENT,
    }


def ticket(p, b):
    """Пределы и резерв по сведениям, известным на сигнале"""
    feed.require(type(b) is int and 0 <= b <= 10_000, "бюджет")
    start, original_reserve, original_slack = (p[k] for k in ("start", "reserve", "slack"))
    feed.require(
        all(type(v) is int and v >= 0 for v in (start, original_reserve, original_slack)),
        "капитал и резерв",
    )
    orders = {security: _ticket_order(o, b) for security, o in sorted(p["orders"].items())}
    original = sum(feed.reserve(o, o["limit"]) for o in p["orders"].values())
    feed.require(original == original_reserve, "сверка исходного резерва")
    reserve = sum(o["reserve"] for o in orders.values())
    released = original - reserve
    return {
        "stage": "SIGNAL", "id": p["id"], "book": p["book"], "signal": p["signal"], "start": start,
        "budget_bp": b, "orders": orders, "sent_weight": sum(o["sent_weight"] for o in orders.values()),
        "blocked": sum(o["bound"] is None for o in orders.values()),
        "original_reserve": original, "original_slack": original_slack,
        "reserve": reserve, "released": released, "slack": original_slack + released,
    }


def _filled_order(o, planned, budget):
    q, price, fee = (o[key] for key in ("q", "price", "fee"))
    sent, m, old, bound = (planned[key] for key in ("sent", "m", "limit", "bound"))
    feed.require(
        type(q) is int and min(0, sent) <= q <= max(0, sent) and type(fee) is int and fee >= 0,
        "исполненное количество или комиссия",
    )
    if q == 0:
        feed.require(price is None and fee == 0, "ответ без исполнения")
        return {
            **planned, "q": 0, "price": None, "fee": 0, "status": REJECTED,
            "weight": 0, "compatible_weight": 0, "cost": 0, "rate_bp": None,
        }
    if price is None:
        raise ValueError("UNKNOWN цена исполнения")
    feed.require(
        type(price) is int and price > 0 and q * (price - old) <= 0
        and fee == abs(q) * price * feed.FEE_BP,
        "цена или комиссия исполнения",
    )
    weight = abs(q) * m * feed.CENT
    rate = feed.rate(o, price)
    within = bound is not None and q * (price - bound) <= 0
    feed.require(within == (rate <= budget), "сетка цены и бюджет")
    return {
        **planned, "q": q, "price": price, "fee": fee,
        "weight": weight, "compatible_weight": weight if within else 0,
        "status": WITHIN if within else OUTSIDE,
        "cost": abs(q) * feed.cost(o, price), "rate_bp": str(rate),
    }


def _report(p, r, planned):
    c = feed.combine(p, r)
    orders = {
        row["security"]: _filled_order(row, planned["orders"][row["security"]], planned["budget_bp"])
        for row in feed.lines(c)
    }
    weight = sum(row["weight"] for row in orders.values())
    compatible = sum(row["compatible_weight"] for row in orders.values())
    cost = sum(row["cost"] for row in orders.values())
    rejected = sum(row["status"] == REJECTED for row in orders.values())
    outside = sum(row["status"] == OUTSIDE for row in orders.values())
    return {
        **planned, "stage": "EXECUTION", "execution": r["execution"], "orders": orders,
        "phase": "PLAN_CLOSE_3" if r["execution"] >= feed.FIRST_SCENARIO else "MODEL",
        "weight": weight, "compatible": compatible, "share": _ratio(compatible, weight),
        "fills": len(orders) - rejected, "rejected": rejected, "outside": outside,
        "signed_cost": cost, "signed_cost_bp": _ratio(cost * 10_000, weight),
        "status": OUTSIDE if outside else WITHIN if weight else UNKNOWN,
    }


def report(p, r, b):
    """Ретроспективная совместимость неизмененных ответов с пределом"""
    return _report(p, r, ticket(p, b))


def _number(value, places, multiplier=1):
    exact = Fraction(value) * multiplier
    decimal = Decimal(exact.numerator) / Decimal(exact.denominator)
    text = f"{decimal:,.{places}f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",")


def _money(amount):
    return _number(amount, 6, Fraction(1, feed.USD)) + " USD"


def _price(cents):
    return _number(cents, 2, Fraction(1, 100)) + " USD" if cents is not None else UNKNOWN


def _bp(rate):
    return _number(rate, 3) + " б.п." if rate is not None else UNKNOWN


def render(result, security=None):
    """Сводка пакета или расшифровка выпуска для одной стадии"""
    r = result
    heading = f"{r['id']}, сигнал {r['signal']}, бюджет {_bp(r['budget_bp'])} с комиссией"
    if security is not None:
        o = r["orders"].get(security)
        if o is None:
            return UNKNOWN
        side = "покупка" if o["sent"] > 0 else "продажа"
        details = [
            heading,
            f"{security}, {side} {abs(o['sent'])} акций. Сигнальная цена {_price(o['m'])}, "
            f"исходный лимит {_price(o['limit'])}",
        ]
        if o["bound"] is None:
            details.append(f"BLOCK - бюджет исключает положительные цены, резерв {_money(o['reserve'])}")
        else:
            details.append(
                f"Предел {_price(o['bound'])}, {o['ticket_status']}, "
                f"расход на пределе {_bp(o['bound_rate_bp'])}, резерв {_money(o['reserve'])}"
            )
        if r["stage"] == "EXECUTION":
            if o["status"] == REJECTED:
                details.append(
                    f"{r['execution']} - REJECTED, подтвержден нулевой ответ. "
                    f"Комиссия {_money(o['fee'])}, расход {_money(o['cost'])}, ставка UNKNOWN при нулевом обороте"
                )
            else:
                details.append(
                    f"{r['execution']} - исполнено {abs(o['q'])}, цена {_price(o['price'])}, {o['status']}. "
                    f"Комиссия {_money(o['fee'])}, расход {_money(o['cost'])}, "
                    f"ставка {_bp(o['rate_bp'])} от {_money(o['weight'])} по сигнальной цене"
                )
        return "\n".join(details)
    if r["stage"] == "SIGNAL":
        return "\n".join((
            heading,
            f"Заявок {len(r['orders'])}, BLOCK {r['blocked']}, номинал по сигналу {_money(r['sent_weight'])}",
            f"Исходный резерв {_money(r['original_reserve'])}, новый {_money(r['reserve'])}, "
            f"высвобождается {_money(r['released'])}, остаток {_money(r['slack'])}",
        ))
    share = _number(r["share"], 2, 100) + "%" if r["share"] is not None else UNKNOWN
    return "\n".join((
        heading,
        f"{r['execution']} ({r['phase']}) - {r['status']}, исполнений {r['fills']}, "
        f"за пределом {r['outside']}, отказов {r['rejected']}",
        f"Совместимый оборот {_money(r['compatible'])} из {_money(r['weight'])} по сигналу ({share})",
        f"Расход исполнений {_money(r['signed_cost'])} ({_bp(r['signed_cost_bp'])} от всего исполненного оборота)",
    ))


def _packages(rows):
    return {
        "packages": len(rows),
        "packages_within": sum(r["status"] == WITHIN for r in rows),
        "within_with_rejections": sum(r["status"] == WITHIN and r["rejected"] > 0 for r in rows),
        "packages_outside": sum(r["status"] == OUTSIDE for r in rows),
        "packages_without_fills": sum(r["status"] == UNKNOWN for r in rows),
        "submitted": sum(len(r["orders"]) for r in rows),
        "fills": sum(r["fills"] for r in rows),
        "rejected": sum(r["rejected"] for r in rows),
        "outside": sum(r["outside"] for r in rows),
    }


def _book(rows):
    weight = sum(r["weight"] for r in rows)
    compatible = sum(r["compatible"] for r in rows)
    return {
        **_packages(rows), "weight": weight, "compatible": compatible,
        "share": _ratio(compatible, weight),
        "meets_95": 20 * compatible >= 19 * weight if weight else None,
    }


def _example(pair):
    if pair is None:
        return None
    r, security, o = pair
    return {
        "id": r["id"], "security": security, "execution": r["execution"], "phase": r["phase"],
        "weight": o["weight"], "cost": o["cost"], "rate_bp": o["rate_bp"],
    }


def study():
    plans = feed.plans()
    tickets = {b: {key: ticket(p, b) for key, p in sorted(plans.items())} for b in feed.BUDGETS}
    replies = feed.replies()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys(), "состав пакетов")
    budget_summary = {}
    primary = {}
    for budget, by_id in tickets.items():
        reports = {key: _report(plans[key], replies[key], t) for key, t in by_id.items()}
        by_book = defaultdict(list)
        for r in reports.values():
            by_book[r["book"]].append(r)
        budget_summary[str(budget)] = {
            "all": _packages(list(reports.values())),
            "by_book": {book: _packages(rows) for book, rows in sorted(by_book.items())},
        }
        if budget == PRIMARY_BUDGET:
            primary = reports
    by_book = defaultdict(list)
    by_phase = defaultdict(list)
    for r in primary.values():
        by_book[r["book"]].append(r)
        by_phase[r["phase"]].append(r)
    order_rows = [(r, key, o) for r in primary.values() for key, o in r["orders"].items()]
    largest = max((x for x in order_rows if x[2]["status"] == OUTSIDE), key=lambda x: x[2]["weight"], default=None)
    favorable = min((x for x in order_rows if x[2]["cost"] < 0), key=lambda x: x[2]["cost"], default=None)
    return {
        "cases": primary,
        "summary": {
            "budget_bp": PRIMARY_BUDGET,
            "all": _packages(list(primary.values())),
            "by_book": {book: _book(rows) for book, rows in sorted(by_book.items())},
            "by_phase": {phase: _packages(rows) for phase, rows in sorted(by_phase.items())},
            "by_budget": budget_summary,
            "largest_outside": _example(largest),
            "most_favorable": _example(favorable),
        },
    }
