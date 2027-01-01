from collections import defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r206 import feed


UNKNOWN = "UNKNOWN"
GAINED, LOST, BOTH, NEITHER, REJECTED = "GAINED", "LOST", "BOTH", "NEITHER", "REJECTED"


def _ratio(amount, weight):
    return str(Fraction(amount, weight)) if weight else None


def _at_limit(o, price):
    return abs(o["sent"]) * feed.cost(o, price) if price is not None else None


def ticket(p):
    """Равные денежные назначения и сохраненные пределы R205 на сигнале"""
    budget, common_bp, original, free = (p[key] for key in ("budget", "common_bp", "reserve", "slack"))
    feed.require(
        all(type(x) is int and x >= 0 for x in (budget, common_bp, original, free))
        and common_bp <= 10_000 and budget == feed.allowance(p),
        "бюджет или исходная касса",
    )
    count = len(p["orders"])
    allocation = budget // count if count else 0
    orders = {}
    for key, o in sorted(p["orders"].items()):
        bound = feed.cap(o, allocation)
        common = o["common"]
        feed.require(common is None or (type(common) is int and common > 0), "общий предел")
        worst = feed.risk(o, bound)
        feed.require(worst <= allocation, "денежное назначение")
        orders[key] = {
            "sent": o["sent"], "m": o["m"], "limit": o["limit"], "bound": bound, "common": common,
            "allocation": allocation, "cost_at_bound": _at_limit(o, bound),
            "common_cost_at_bound": _at_limit(o, common),
            "worst": worst, "common_worst": feed.risk(o, common),
            "reserve": feed.reserve(o, bound), "common_reserve": feed.reserve(o, common),
        }
    feed.require(original == sum(feed.reserve(o, o["limit"]) for o in p["orders"].values()), "исходный резерв")
    worst, common_worst, reserve, common_reserve = (
        sum(o[key] for o in orders.values()) for key in ("worst", "common_worst", "reserve", "common_reserve")
    )
    cash = original + free
    feed.require(max(worst, common_worst) <= budget, "бюджет пакета")
    feed.require(max(reserve, common_reserve) <= cash, "обеспечение покупок")
    return {
        "stage": "SIGNAL", "id": p["id"], "book": p["book"], "signal": p["signal"], "start": p["start"],
        "budget": budget, "budget_bp": feed.LIMIT_BP, "allocation": allocation,
        "division_remainder": budget - allocation * count, "worst": worst, "common_worst": common_worst,
        "cash": cash, "original_reserve": original, "common_bp": common_bp,
        "reserve": reserve, "common_reserve": common_reserve,
        "slack": cash - reserve, "common_slack": cash - common_reserve,
        "orders": orders,
    }


def _comparison(equal, common):
    if equal is None:
        return REJECTED
    if equal:
        return BOTH if common else GAINED
    return LOST if common else NEITHER


def _filled_order(row, planned):
    q, price, fee = (row[key] for key in ("q", "price", "fee"))
    if type(q) is int and q != 0 and price is None:
        raise ValueError("UNKNOWN цена исполнения")
    item = feed.item(row)
    if item is None:
        return {
            **planned, "q": 0, "price": None, "fee": 0, "weight": 0, "required": None,
            "cost": 0, "rate_bp": None,
            "compatible": None, "common_compatible": None, "comparison": REJECTED,
        }
    equal = feed.compatible(row, planned["bound"])
    common = feed.compatible(row, planned["common"])
    feed.require(equal == (item["u"] <= planned["allocation"]), "цена и назначение")
    return {
        **planned, "q": q, "price": price, "fee": fee,
        "weight": item["v"], "required": item["u"], "cost": abs(q) * feed.cost(row, price),
        "rate_bp": str(feed.rate(row, price)),
        "compatible": equal, "common_compatible": common, "comparison": _comparison(equal, common),
    }


def _report(p, r, planned):
    c = feed.combine(p, r)
    orders = {
        row["security"]: _filled_order(row, planned["orders"][row["security"]])
        for row in feed.lines(c)
    }
    weight = sum(o["weight"] for o in orders.values())
    compatible = sum(o["weight"] for o in orders.values() if o["compatible"])
    common_compatible = sum(o["weight"] for o in orders.values() if o["common_compatible"])
    gained = [o["weight"] for o in orders.values() if o["comparison"] == GAINED]
    lost = [o["weight"] for o in orders.values() if o["comparison"] == LOST]
    rejected = sum(o["comparison"] == REJECTED for o in orders.values())
    feed.require(compatible - common_compatible == sum(gained) - sum(lost), "сверка весов")
    return {
        **planned, "stage": "EXECUTION", "execution": r["execution"], "orders": orders,
        "phase": "PLAN_CLOSE_3" if r["execution"] >= feed.FIRST_SCENARIO else "MODEL",
        "weight": weight, "compatible": compatible, "share": _ratio(compatible, weight),
        "common_compatible": common_compatible, "common_share": _ratio(common_compatible, weight),
        "share_delta": _ratio(compatible - common_compatible, weight),
        "gained": len(gained), "gained_weight": sum(gained), "lost": len(lost), "lost_weight": sum(lost),
        "fills": len(orders) - rejected, "rejected": rejected, "status": "PASS" if weight else UNKNOWN,
    }


def report(p, r):
    """Оценка двух заранее заданных пределов на сохраненных ответах"""
    return _report(p, r, ticket(p))


def _number(value, places, multiplier=1):
    exact = Fraction(value) * multiplier
    decimal = Decimal(exact.numerator) / Decimal(exact.denominator)
    text = f"{decimal:,.{places}f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",")


def _money(amount):
    return _number(amount, 6, Fraction(1, feed.USD)) + " USD" if amount is not None else UNKNOWN


def _price(cents):
    return _number(cents, 2, Fraction(1, 100)) + " USD" if cents is not None else "BLOCK"


def _percent(share):
    return _number(share, 3, 100) + "%" if share is not None else UNKNOWN


def _status(value):
    return REJECTED if value is None else "WITHIN" if value else "OUTSIDE"


def render(result, security=None):
    """Сводка пакета или пояснение одной заявки по выпуску"""
    r = result
    heading = f"{r['id']}, сигнал {r['signal']} - {r['budget_bp']} б.п. от NAV, бюджет {_money(r['budget'])}"
    common_label = f"R205, {r['common_bp']} б.п. цены"
    if security is not None:
        o = r["orders"].get(security)
        if o is None:
            return UNKNOWN
        side = "покупка" if o["sent"] > 0 else "продажа"
        details = [
            heading,
            f"{security}, {side} {abs(o['sent'])} акций. Метка {_price(o['m'])}, лимит {_price(o['limit'])}",
            f"Равное назначение {_money(o['allocation'])} - предел {_price(o['bound'])}, "
            f"верхний расход {_money(o['worst'])}, резерв {_money(o['reserve'])}",
            f"{common_label} - предел {_price(o['common'])}, "
            f"верхний расход {_money(o['common_worst'])}, резерв {_money(o['common_reserve'])}",
        ]
        if r["stage"] == "EXECUTION":
            if o["q"] == 0:
                details.append(f"{r['execution']} - REJECTED, подтвержден нулевой ответ, вес 0 USD")
            else:
                details.append(
                    f"{r['execution']} - исполнено {abs(o['q'])} по {_price(o['price'])}, вес {_money(o['weight'])}. "
                    f"Равное {_status(o['compatible'])}, R205 {_status(o['common_compatible'])}. "
                    f"Бюджет для всей строки при этой цене {_money(o['required'])}, "
                    f"расход на исполненном количестве {_money(o['cost'])}"
                )
        return "\n".join(details)
    if r["stage"] == "SIGNAL":
        return "\n".join((
            heading,
            f"{len(r['orders'])} заявок, выделено по {_money(r['allocation'])}, "
            f"остаток деления {_money(r['division_remainder'])}",
            f"Равное деление - верхний расход {_money(r['worst'])}, резерв {_money(r['reserve'])}, "
            f"свободно после резерва {_money(r['slack'])}",
            f"{common_label} - верхний расход {_money(r['common_worst'])}, резерв {_money(r['common_reserve'])}, "
            f"свободно после резерва {_money(r['common_slack'])}",
        ))
    return "\n".join((
        heading,
        f"{r['execution']} ({r['phase']}) - исполнений {r['fills']}, отказов {r['rejected']}",
        f"Номинал исполнений по сигналу {_money(r['weight'])}",
        f"Совместимый оборот при равном делении {_money(r['compatible'])} ({_percent(r['share'])}), "
        f"при {common_label} {_money(r['common_compatible'])} ({_percent(r['common_share'])})",
        f"Приобретено {r['gained']} строк на {_money(r['gained_weight'])}, "
        f"потеряно {r['lost']} на {_money(r['lost_weight'])}",
    ))


def _counts(rows):
    return {
        "packages": len(rows),
        "submitted": sum(len(r["orders"]) for r in rows),
        **{key: sum(r[key] for r in rows) for key in ("fills", "rejected", "gained", "lost")},
    }


def _book(rows):
    totals = {
        key: sum(r[key] for r in rows)
        for key in ("weight", "compatible", "common_compatible", "gained_weight", "lost_weight")
    }
    w, equal, common = (totals[k] for k in ("weight", "compatible", "common_compatible"))
    return {
        **_counts(rows), **totals,
        "share": _ratio(equal, w), "common_share": _ratio(common, w), "share_delta": _ratio(equal - common, w),
        "meets_95": 20 * equal >= 19 * w if w else None,
        "common_meets_95": 20 * common >= 19 * w if w else None,
    }


def _example(pair):
    if pair is None:
        return None
    r, key, o = pair
    return {
        "id": r["id"], "execution": r["execution"], "phase": r["phase"], "security": key,
        "weight": o["weight"], "required": o["required"], "cost": o["cost"],
    }


def study():
    plans = feed.plans()
    tickets = {key: ticket(p) for key, p in sorted(plans.items())}
    replies = feed.replies()
    feed.require(len(plans) == 36 and plans.keys() == replies.keys(), "набор решений")
    cases = {key: _report(plans[key], replies[key], t) for key, t in tickets.items()}
    by_book = defaultdict(list)
    by_phase = defaultdict(list)
    for r in cases.values():
        by_book[r["book"]].append(r)
        by_phase[r["phase"]].append(r)
    orders = [(r, key, o) for r in cases.values() for key, o in r["orders"].items()]
    examples = {
        status: _example(max(
            (item for item in orders if item[2]["comparison"] == status),
            key=lambda item: item[2]["weight"], default=None,
        ))
        for status in (GAINED, LOST)
    }
    return {
        "cases": cases,
        "summary": {
            "all": _counts(list(cases.values())),
            "by_book": {book: _book(rows) for book, rows in sorted(by_book.items())},
            "by_phase": {phase: _counts(rows) for phase, rows in sorted(by_phase.items())},
            "largest_gained": examples[GAINED], "largest_lost": examples[LOST],
        },
    }
