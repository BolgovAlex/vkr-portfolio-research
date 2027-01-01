"""Два учета одной выручки и условная стоимость по R170"""

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r169 import feed as risk_feed

F, BUDGET, BOOKS = risk_feed.F, risk_feed.BUDGET, risk_feed.BOOKS
ZERO, ONE, require = risk_feed.ZERO, risk_feed.ONE, risk_feed.require
ADMITTED = ("PROP", "ALLOC")
STATES = (*ADMITTED, "STOP", "UNKNOWN")


@dataclass(frozen=True, slots=True)
class Balance:
    stock: tuple
    cash: Fraction
    due: Fraction
    fee: Fraction

    @property
    def nav(self):
        return self.cash + self.due + sum(self.stock, ZERO)


def frame(c, e, z):
    """Фиксированные продажи и покупка до доступного лимита"""
    require(len(c) == len(z) > 0 and min((*c, *z, e)) >= 0
            and sum(c, ZERO) + e <= 1, "Входящий счет")
    h = tuple(min(x, y) for x, y in zip(c, z, strict=True))
    d = tuple(x - y for x, y in zip(z, h, strict=True))
    cash = 1 - e - sum(c, ZERO)
    sales = e + sum((x - y for x, y in zip(c, h, strict=True)), ZERO)
    buys = sum(d, ZERO)
    u = min(buys, cash / (1 + F))
    prop = tuple(x * u / buys if buys else ZERO for x in d)
    return dict(c=c, e=e, z=z, h=h, d=d, C=cash, S=sales, P=buys, U=u, prop=prop)


def _feasible(balance):
    require(balance.cash >= 0 and balance.nav > 0
            and 10 * max(balance.stock) <= balance.nav
            and 5 * sum(balance.stock, ZERO) <= 4 * balance.nav,
            "Касса или доли этапа")


def balances(book, p):
    """После первой покупки и после полного зачисления и второй покупки"""
    u = sum(p, ZERO)
    require(u == book["U"] and sum(book["d"], ZERO) == book["P"]
            and tuple(h + d for h, d in zip(book["h"], book["d"], strict=True)) == book["z"]
            and all(0 <= v <= d for v, d in zip(p, book["d"], strict=True)),
            "Сумма или состав первой покупки")
    first = Balance(
        tuple(h + v for h, v in zip(book["h"], p, strict=True)),
        book["C"] - (1 + F) * u,
        (1 - F) * book["S"],
        F * (book["S"] + u),
    )
    final = Balance(
        book["z"],
        first.cash + first.due - (1 + F) * (book["P"] - u),
        ZERO,
        F * (book["S"] + book["P"]),
    )
    require(first.nav == 1 - first.fee and final.nav == 1 - final.fee,
            "Сверка кассы, требования и комиссий")
    for step in (first, final):
        _feasible(step)
    return first, final


def stage_risk(paths, balance):
    h, b = (tuple(risk_feed.raw_loss(balance.stock, r) for r in paths[k]) for k in ("H", "B"))
    return risk_feed.risks(h, b)[0]["ROBUST"] + balance.fee


def mark(balance, actual):
    """Закрытие при ожидаемой выручке либо при ее переносе в кассу"""
    require(all(type(r) in (Fraction, int) and r >= -1 for r in actual),
            "Нет изменений на закрытии")
    moves = tuple(zip(balance.stock, actual, strict=True))
    gross = 1 + sum((x * r for x, r in moves), ZERO)
    stocks = sum((x * (1 + r) for x, r in moves), ZERO)
    net = balance.cash + balance.due + stocks
    settled = (balance.cash + balance.due) + stocks
    require(net > 0 and net == settled == gross - balance.fee, "Оценка на закрытии")
    return net, gross


def outcomes(rows):
    fields = ("active", "prop", "alloc", "stop", "unknown", "staged",
              "better", "same", "worse", "hits_first", "hits_final", "fee_flip")
    result = {key: dict.fromkeys(fields, 0) for key in BOOKS}
    last_end = None
    for row in rows:
        day, end = row["day"], row["end"]
        require(day < end and (last_end is None or day == last_end), "Календарь")
        last_end = end
        if not row["ready"]:
            continue
        pending = {}
        for key in BOOKS:
            book = row["books"][key]
            status = book["status"]
            require(status in STATES, "Статус пакета")
            out = result[key]
            out["active"] += 1
            out[status.lower()] += 1
            if status not in ADMITTED:
                continue
            first, final = balances(book, book["chosen"])
            r_first, r_final = (stage_risk(row["paths"], b) for b in (first, final))
            require(r_first <= BUDGET and r_final == book["target_risk"] <= BUDGET,
                    "Риск первого или полного пакета")
            require((status == "PROP" and book["chosen"] == book["prop"]
                     and r_first == book["prop_risk"])
                    or (status == "ALLOC" and 0 < book["U"] < book["P"]
                        and book["prop_risk"] > BUDGET),
                    "Основание допуска")
            staged = 0 < book["U"] < book["P"]
            out["staged"] += staged
            pending[key] = first, final, staged
        if not pending:
            continue

        actual = row["actual"]
        for key, (first, final, staged) in pending.items():
            n_first, g_first = mark(first, actual)
            n_final, g_final = mark(final, actual)
            if not staged:
                continue
            out = result[key]
            if n_first > n_final:
                out["better"] += 1
            elif n_first == n_final:
                out["same"] += 1
            else:
                out["worse"] += 1
            out["hits_first"] += n_first <= 1 - BUDGET
            out["hits_final"] += n_final <= 1 - BUDGET
            out["fee_flip"] += (n_first - n_final) * (g_first - g_final) < 0

    require(result["H"]["active"] > 0, "Нет активных сигналов")
    return result
