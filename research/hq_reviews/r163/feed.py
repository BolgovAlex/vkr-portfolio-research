"""Самофинансирование прежнего счета при отложенной выручке"""

from math import fsum, isclose
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r162 import feed as old
from r162.feed import BOOKS, DAYS, EPS, K, START, require

FEES = (10, 3)
GRID = (0, 25, 50, 75, 100)
BASE = 0
HOT = 10
BUY = "buy"
SYM = (BASE, HOT)
BOX = (BASE, HOT, BUY)


def buy_only(c, e, w, fee):
    """Дополнительная вершина цен. Дорожают только покупки"""
    require(fee in FEES and len(c) == len(w), "Комиссия или позиции")
    f = fee / 10000
    s = HOT / 10000
    A = 1.0
    for _ in range(16):
        trades = tuple(A * y - x for x, y in zip(c, w, strict=True))
        buys = fsum(x for x in trades if x > 0)
        sells = e + fsum(-x for x in trades if x < 0)
        a = 1 - (s + f * (1 + s)) * buys - f * sells
        if abs(a - A) <= 1e-15 and 0 < A <= 1:
            return dict(A=A, payment=buys * (1 + s) * (1 + f), proceeds=sells * (1 - f))
        A = a
    raise ValueError("Нет решения для асимметричной цены")


def demand(entry, fee, price, pct):
    """Знаковая потребность в деньгах в долях вложенного входящего счета"""
    require(pct in GRID, "Доля зачета")
    point = entry["points"][fee, price]
    return point["payment"] - entry["cash"] - pct / 100 * point["proceeds"]


def funded(need, pct):
    """need задается на единицу начального капитала уменьшенной книги"""
    require(pct in GRID and 0 <= need < float("inf"), "Сумма или доля счета")
    return pct / 100 * need <= 1 - pct / 100 + EPS


def decision(item):
    entry, w = old.decision(item)
    points = {}
    for f in FEES:
        for price in SYM:
            points[f, price] = entry["points"][f, price]
        points[f, BUY] = buy_only(item["c"], item["e"], w, f)
        require(
            points[f, HOT]["A"] <= points[f, BUY]["A"] + 1e-12
            and points[f, BUY]["A"] <= points[f, BASE]["A"] + 1e-12,
            "Порядок цен",
        )
        for price in BOX:
            p = points[f, price]
            left = entry["cash"] + p["proceeds"] - p["payment"]
            require(
                abs(left - p["A"] * (1 - entry["weight"])) <= 1e-12 and left >= -EPS,
                "Расчетная касса",
            )
    return dict(cash=entry["cash"], weight=entry["weight"], points=points), w


def panel(root):
    """Масштабы входящего счета при обычных ценах до текущего сигнала"""
    tape = iter(old.previous.events(Path(root), with_close=True, through=DAYS[-2]))
    values = {b: {f: 1.0 for f in FEES} for b in BOOKS}
    cash = {b: {f: 1.0 for f in FEES} for b in BOOKS}
    rows = []
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        pending = {b: decision(src["books"][b]) for b in BOOKS}
        for b, (entry, _) in pending.items():
            entry["base"] = values[b].copy()
            for f in FEES:
                require(
                    abs(entry["cash"] * values[b][f] - cash[b][f]) <= EPS, "Связь кассы"
                )
        tag, closed = next(tape)
        require(
            tag == "close" and (closed["day"], closed["end"]) == (day, end), "Закрытие"
        )
        books = {}
        for b, (entry, w) in pending.items():
            g = old.outcome(w, closed["actual"])
            check = closed["books"][b]
            require(
                check["missing_weight"] == 0
                and isclose(
                    g * entry["points"][3, BASE]["A"],
                    check["multiplier"],
                    rel_tol=1e-12,
                    abs_tol=1e-12,
                ),
                "Исход архива",
            )
            for f in FEES:
                after = values[b][f] * entry["points"][f, BASE]["A"]
                cash[b][f] = after * (1 - entry["weight"])
                values[b][f] = after * g
            books[b] = dict(entry, G=g)
        rows.append(dict(day=day, end=end, ready=bool(job["ready"]), books=books))
    require(
        next(tape, None) is None
        and len(rows) == 270
        and sum(bool(r["ready"]) for r in rows) == 205,
        "Охват",
    )
    return tuple(rows)


def hm_dates(rows, fee):
    """Календарь нижней границы исходного H/M из R162, только для диагностики"""
    return old.calendar(rows, "HM", fee, HOT)


def steps(rows, book, fee, dates=()):
    """Сохраненный путь SYM. V до сделки, вход и выбранная цена"""
    use = set(dates)
    require(
        fee in FEES
        and len(use) == len(dates) <= K
        and all(type(i) is int and 0 <= i < len(rows) for i in use),
        "Календарь",
    )
    v = 1.0
    for i, r in enumerate(rows):
        e = r["books"][book]
        price = HOT if i in use else BASE
        yield v, e, price
        v *= e["points"][fee, price]["A"] * e["G"]
