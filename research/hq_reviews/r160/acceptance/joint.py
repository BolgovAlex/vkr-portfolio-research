"""Сборка выбора, исполнения и второго решения для шести открытых счетов"""

from fractions import Fraction
from functools import cache
from math import prod
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r160 import feed
from r160.results.astra.api import choose
from r160.results.sol_1.api import markowitz
from r160.results.sol_2.api import desk
from r160.results.sol_3.api import advance
from r160.results.sol_4.api import release

LIMIT = Fraction(201, 200)


def check(ok, field):
    if not ok:
        raise ValueError("STOP " + field)


def score(s, q, m):
    order = feed.order(s, q)
    check(order.ok, "Лимит полного пакета")
    return prod(feed.wealth(s, order, m))


def compare(s, c, m):
    check(c["feasible"] == m["feasible"] > 0, "Множество сравнения")
    leaders = (score(s, c["h"], "H"), score(s, c["b"], "B"))

    def ratio(q):
        return max(
            Fraction(v, score(s, q, k))
            for k, v in zip(("H", "B"), leaders, strict=True)
        )

    minimum = Fraction(*c["ratio"])
    check(minimum == ratio(c["minimax"]) and minimum >= 1, "Свидетель")
    check((minimum <= LIMIT) == (c["status"] == "PLAN") == (c["within"] > 0), "Допуск")
    check(m["within"] == (ratio(m["q"]) <= LIMIT), "Марковиц")
    if c["q"] is None:
        check(c["status"] == "CONFLICT", "Отказ")
        return None
    check(minimum <= ratio(c["q"]) <= LIMIT, "Потери при полном исполнении")
    check(c["turn"] == feed.order(s, c["q"]).turn, "Оборот")
    alternatives = [
        feed.order(s, q).turn for q in (c["h"], c["b"]) if ratio(q) <= LIMIT
    ]
    if alternatives:
        saved = min(alternatives) - c["turn"]
        check(saved >= 0, "Экономия")
        return saved
    return None


def transition(s, answer, variant):
    c = answer["choice"]
    status = answer["status"]
    if c["status"] == "CONFLICT" or status == "SKIP":
        check(
            all(
                answer[k] is None
                for k in ("next_book", "fills", "ledger", "next_choice", "next_m")
            ),
            "Лишний переход",
        )
        if c["status"] == "CONFLICT":
            check(
                status == "CONFLICT" and answer["orders"] is None, "Приказы при отказе"
            )
        else:
            check(feed.fills(feed.order(s, c["q"]), variant) is None, "Пропуск")
        return dict(status=status)
    p = feed.order(s, c["q"])
    sold, bought = feed.fills(p, variant)
    check(answer["fills"] == dict(sold=sold, bought=bought), "Исполнение")
    check(status == ("WAIT" if sold != p.sell else "RELEASE"), "Продажи")
    check(
        (sold == p.sell or bought == feed.ZERO) and answer["release"]["max_bp"] >= 10,
        "Допуск покупок",
    )
    q = tuple(x - y + z for x, y, z in zip(s.qty, sold, bought, strict=True))
    next_book = feed.validate(feed.Book(**answer["next_book"]))
    price, div, h, b = feed.following(s)
    debit = feed.value(s.price, bought) * 1002001 // 1000000
    credit = feed.value(s.price, sold) * 998001 // 1000000
    free = s.cash - debit
    paid = s.pending + s.rights
    rights = feed.value(div, q)
    nav = free + paid + credit + feed.value(s.price, q)
    log = answer["ledger"]
    check(
        free >= 0
        and next_book
        == feed.Book(s.name + "-next", price, q, free + paid + credit, 0, rights, h, b),
        "Второй счет",
    )
    check(
        nav == s.nav - log["fee"] - log["slip"] == log["nav_after"]
        and log["next_nav"] == next_book.nav,
        "Баланс",
    )
    check(
        (log["free"], log["credit"], log["debit"], log["paid"], log["new_rights"])
        == (free, credit, debit, paid, rights),
        "Проводки",
    )
    if status == "RELEASE":
        check(feed.order(s, q).ok, "Лимиты после покупки")
    compare(next_book, answer["next_choice"], answer["next_m"])
    return dict(
        status=status,
        sold=sum(sold),
        bought=sum(bought),
        remaining=q,
        free=free,
        credit=credit,
        fee=log["fee"],
        slip=log["slip"],
        nav_after=nav,
        new_rights=rights,
        next_cash=next_book.cash,
        next_nav=next_book.nav,
        next_status=answer["next_choice"]["status"],
        next_q=answer["next_choice"]["q"],
        next_m=answer["next_m"]["q"],
        max_bp=answer["release"]["max_bp"],
    )


def main():
    services = dict(
        choose=cache(choose),
        markowitz=cache(markowitz),
        release=release,
        advance=advance,
    )
    data = {}
    for s in feed.cases():
        c = services["choose"](s)
        m = services["markowitz"](s)
        for role, result in (("astra", c), ("sol_1", m)):
            summary = HERE.parent / "results" / role / "output" / "summary.json"
            check(
                json.loads(summary.read_text())["result"][s.name]
                == json.loads(json.dumps(result)),
                role,
            )
        saved = compare(s, c, m)
        variants = {v: transition(s, desk(s, v, **services), v) for v in feed.VARIANTS}
        data[s.name] = dict(
            feasible=c["feasible"],
            within=c["within"],
            delta_bp=c["delta_bp"],
            q=c["q"],
            turn=c["turn"],
            saved=saved,
            m=m["q"],
            m_within=m["within"],
            variants=variants,
        )
    steps = [
        v for x in data.values() for v in x["variants"].values() if "next_status" in v
    ]
    result = dict(
        scope="TEST",
        money_per_usd=feed.USD,
        plans=sum(v["q"] is not None for v in data.values()),
        cheaper=sum((v["saved"] or 0) > 0 for v in data.values()),
        m_within=sum(v["m_within"] for v in data.values()),
        transfers=len(steps),
        wait=sum(v["status"] == "WAIT" for v in steps),
        cases=data,
    )
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
