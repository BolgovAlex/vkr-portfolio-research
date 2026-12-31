"""Один кандидат по известным ценам при неподвижных непокрытых позициях"""

from fractions import Fraction as F
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r138 import feed as previous

V = previous.V
STRICT_END = previous.STRICT_END
BUY = F(2001, 10**6)
SELL = F(1999, 10**6)
ONE = F(1, 10)
ALL = F(4, 5)
Z = F(0)
MODES = ("complete", "skip", "lock")


def total(xs):
    return sum(xs, Z)


def amount(x):
    if isinstance(x, bool):
        raise ValueError("Логическое значение")
    return F(str(x))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def candidate(c, e, w, prices):
    """Возможная сделка до допуска, в исходном порядке бумаг"""
    c, w = tuple(map(amount, c)), tuple(map(amount, w))
    e = amount(e)
    prices = tuple(None if p is None else amount(p) for p in prices)
    check(
        len(c) == len(w) == len(prices)
        and all(0 <= x <= 1 for x in (*c, e, *w))
        and total(c) + e <= 1,
        "Доли",
    )
    check(all(p is None or p > 0 for p in prices), "Цена")
    known = tuple(i for i, p in enumerate(prices) if p is not None)
    held = tuple(i for i, p in enumerate(prices) if p is None and c[i] > 0)
    skipped = tuple(
        i for i, p in enumerate(prices) if p is None and not c[i] and w[i] > 0
    )
    before = tuple(
        x * V // p if p is not None else (None if x else 0)
        for x, p in zip(c, prices, strict=True)
    )
    k = tuple(
        p * d / V if p is not None else Z for p, d in zip(prices, before, strict=True)
    )
    X = total(c[i] for i in held)
    m = max((c[i] for i in held), default=Z)
    C = 1 - e - total(k) - X
    A0 = 1 - BUY * total(max(Z, w[i] - k[i]) for i in known) - SELL * (e + total(k))
    check(0 <= C <= 1 and 0 <= A0 <= 1, "База расходов")
    K = ALL * A0 - X
    cap = {i: min(w[i], ONE * A0) for i in known}
    h = {i: min(k[i], cap[i]) for i in known}
    H = total(h.values())
    cost_cap = None
    if K < 0:
        v = {i: Z for i in known}
    elif H > K:
        v = {i: h[i] * K / H for i in known}
    else:
        need = total(cap[i] - h[i] for i in known)
        room = min(need, K - H, C / (1 + BUY))
        if held:
            sales = e + total(
                k[i] - (h[i] * V // prices[i]) * prices[i] / V for i in known
            )
            cost_cap = max(Z, (1 - 10 * m - SELL * sales) / BUY)
            room = min(room, cost_cap)
        v = {i: h[i] + ((cap[i] - h[i]) * room / need if need else Z) for i in known}
    target = tuple(
        v[i] * V // p if p is not None else before[i] for i, p in enumerate(prices)
    )
    change = tuple(
        target[i] - before[i] if p is not None else 0 for i, p in enumerate(prices)
    )
    group = "old" if held else ("new" if skipped else "complete")
    return dict(
        c=c,
        e=e,
        w=w,
        prices=prices,
        known=known,
        held=held,
        skipped=skipped,
        group=group,
        before=before,
        k=k,
        X=X,
        m=m,
        C=C,
        A0=A0,
        K=K,
        H=H,
        cost_cap=cost_cap,
        target=target,
        delta=change,
    )


def checks(s):
    """Конечный тест на всех верхних границах стоимости непокрытых позиций"""
    known, held, p = s["known"], s["held"], s["prices"]
    v = {i: p[i] * s["target"][i] / V for i in known}
    B = total(max(Z, v[i] - s["k"][i]) for i in known)
    S = s["e"] + total(max(Z, s["k"][i] - v[i]) for i in known)
    A = 1 - BUY * B - SELL * S
    funds = s["C"] >= (1 + BUY) * B
    equity = total(v.values()) + s["X"] <= ALL * A
    individual = max((*v.values(), s["m"])) <= ONE * A
    covered = all(v[i] <= s["w"][i] for i in known)
    frozen = all(s["c"][i] <= s["w"][i] for i in held)
    return dict(
        funds=funds,
        equity=equity,
        individual=individual,
        covered=covered,
        frozen=frozen,
    )


def decide(s, mode):
    """None при отказе, иначе кортеж целых заявок, включая пустое действие"""
    check(mode in MODES, "Режим")
    if mode == "complete" and s["group"] != "complete":
        return None
    if mode == "skip" and s["held"]:
        return None
    return s["delta"] if all(checks(s).values()) else None


def walk(root, *, through=previous.DAYS[-1]):
    for u in previous.nominal(root, through=through):
        yield dict(
            candidate(u["c"], u["e"], u["w"], u["prices"]),
            day=u["day"],
            end=u["end"],
            ready=u["ready"],
        )
