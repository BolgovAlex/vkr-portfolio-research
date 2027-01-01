"""Фиксация двух частей покупки до открытия месячного исхода"""

from math import fsum, isfinite, log
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous
from r152.feed import DAYS, EPS, DELTA, require, interval

BOOKS = previous.BOOKS
BPS = (0, 10, 25, 50, 100)
FEE = 0.001
PRIMARY = 10


def solve(c, e, w, cash, bp, wait=False):
    """Масштаб при заданном пределе второй оплаты"""
    require(bp in BPS and len(c) == len(w), "Предел или состав")
    require(
        min(c, default=0) >= 0
        and min(w, default=0) >= 0
        and e >= 0
        and cash >= 0
        and abs(cash + fsum(c) + e - 1) <= EPS,
        "Входящая касса",
    )
    W = fsum(w)
    top = max(w, default=0)
    require(W <= 0.8 + EPS and top <= 0.1 + EPS, "Лимит долей")
    A = 1.0
    s = bp / 10000
    for _ in range(16):
        trades = tuple(A * y - x for x, y in zip(c, w, strict=True))
        P = fsum(d for d in trades if d > 0)
        S = e + fsum(-d for d in trades if d < 0)
        pay = (1 + FEE) * P
        first = 0.0 if wait else min(pay, cash)
        D = pay - first
        a = 1 - FEE * (P + S) - s * D
        if abs(a - A) <= 1e-15 and A > 0:
            L = (1 - FEE) * S
            remain = cash - first + L - (1 + s) * D
            require(
                remain >= -EPS and abs(remain - A * (1 - W)) <= 1e-12,
                "Баланс двух частей",
            )
            return dict(A=A, P=P, S=S, L=L, first=first, D=D, stock=A * W, top=A * top)
        A = a
    raise ValueError("Уравнение расходов не сошлось")


def decision(item):
    """Планы SPLIT и WAIT и одно сокращение CUT на состоянии данной книги"""
    c, e = item["c"], item["e"]
    w = tuple(x / (1 - item["fee"]) for x in item["x"])
    cash = max(0.0, 1 - fsum(c) - e)
    full = solve(c, e, w, cash, 0)
    delayed = full["D"] > 0
    plans = {}
    for bp in BPS:
        split = solve(c, e, w, cash, bp) if bp and delayed else full
        wait = solve(c, e, w, cash, bp, True) if delayed else full
        plans[bp] = dict(split=split, wait=wait)
    ratio = full["first"] / ((1 + FEE) * full["P"]) if full["P"] else 1.0
    targets = tuple(full["A"] * y for y in w)
    omitted = tuple(
        (1 - ratio) * max(x - old, 0.0) for x, old in zip(targets, c, strict=True)
    )
    kept = tuple(x - drop for x, drop in zip(targets, omitted, strict=True))
    cap = 1 - FEE * (full["S"] + ratio * full["P"])
    require(abs(fsum(omitted) * (1 + FEE) - full["D"]) <= 1e-12, "Остаток покупки")
    require(
        fsum(kept) <= 0.8 * cap + EPS
        and max(kept, default=0) <= 0.1 * cap + EPS
        and min(kept, default=0) >= -EPS
        and abs(cap - fsum(kept) - (cash - full["first"] + full["L"])) <= 1e-12,
        "Сокращение",
    )
    cut = dict(buy=ratio * full["P"], missing=fsum(omitted), stock=fsum(kept), cap=cap)
    entry = dict(cash=cash, W=fsum(w), delayed=delayed, plans=plans, cut=cut)
    return entry, (w, kept, omitted)


def mark(weights, actual):
    """Использовать исходы только для положительных долей"""
    terms = []
    for q, r in zip(weights, actual, strict=True):
        if r is None:
            require(q == 0, "Нет исхода позиции")
        else:
            require(isfinite(r) and r >= -1, "Исход позиции")
            terms.append(q * r)
    return fsum(terms)


def close(entry, vectors, actual):
    w, kept, omitted = vectors
    g = 1 + mark(w, actual)
    R = mark(omitted, actual)
    net = entry["cut"]["cap"] + mark(kept, actual)
    full = entry["plans"][0]["split"]["A"] * g
    require(
        0 < net < float("inf")
        and g > 0
        and abs(net - (full - R + FEE * entry["cut"]["missing"])) <= EPS,
        "Исход CUT",
    )
    return dict(entry, G=g, R=R, cut_net=net)


def value(entry, bp, rule, z):
    """Множитель к следующей оценке при уже заданных количествах"""
    require(rule in ("split", "wait") and 0 <= z <= bp, "Вторая цена")
    p = entry["plans"][bp][rule]
    return p["A"] * entry["G"] + (bp - z) / 10000 * p["D"]


def contrast(entry, bp, other, z):
    """Логарифм отношения следующей оценки SPLIT к выбранному контролю"""
    require(other in ("cut", "wait", "full"), "Контроль")
    if other == "cut":
        control = entry["cut_net"]
    elif other == "wait":
        control = value(entry, bp, "wait", z)
    else:
        control = value(entry, 0, "split", 0)
    return log(value(entry, bp, "split", z) / control)


def panel(root, *, with_close=False):
    tape = iter(previous.events(Path(root), with_close=with_close, through=DAYS[-2]))
    rows = []
    for day, end in zip(DAYS[:-1], DAYS[1:], strict=True):
        tag, src = next(tape)
        job = src["job"]
        require(tag == "signal" and (job["day"], job["end"]) == (day, end), "Сигнал")
        pending = {b: decision(src["books"][b]) for b in BOOKS}
        if with_close:
            tag, closed = next(tape)
            require(
                tag == "close" and (closed["day"], closed["end"]) == (day, end),
                "Закрытие",
            )
            books = {
                b: close(entry, weights, closed["actual"])
                for b, (entry, weights) in pending.items()
            }
        else:
            books = {b: entry for b, (entry, _) in pending.items()}
        rows.append(dict(day=day, end=end, ready=bool(job["ready"]), books=books))
    require(
        next(tape, None) is None
        and len(rows) == 270
        and sum(bool(r["ready"]) for r in rows) == 205
        and DAYS[-1] == "2019-06-28",
        "Окно",
    )
    return tuple(rows)
