"""Разовые переносы на прежних состояниях B в пределах каждой стороны сделки"""

from math import fsum, isfinite, log1p
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r134 import feed as previous

N = previous.DAYS.index(previous.STRICT_END)
DAYS = previous.DAYS[: N + 1]
FEE = previous.FEE
EPS = 1e-10
DELTA = log1p(0.005) / 12
ARMS = ("base", "hist", "equal", "full", "dust_hist", "dust_equal")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sides(c, e, target):
    buys = fsum(max(0.0, q - a) for a, q in zip(c, target, strict=True))
    sells = e + fsum(max(0.0, a - q) for a, q in zip(c, target, strict=True))
    return buys, sells


def rooms(x, h, c, cap, ids, side, direction):
    mass = fsum(x[i] for i in ids)
    ref = fsum(h[i] for i in ids)
    require(
        direction in ("hist", "equal") and side in ("buy", "sell"), "Сторона и ориентир"
    )
    inc, dec = {}, {}
    if len(ids) < 2:
        return 0.0, inc, dec
    for i in ids:
        y = (h[i] / ref) * mass if direction == "hist" else mass / len(ids)
        lo, hi = (c[i], cap) if side == "buy" else (0.0, min(c[i], cap))
        inc[i] = max(0.0, min(y, hi) - x[i])
        dec[i] = max(0.0, x[i] - max(y, lo))
    return min(fsum(inc.values()), fsum(dec.values())), inc, dec


def apply(target, x, c, capacity, amount):
    bound, p, d = capacity
    require(0 <= amount <= bound, "Недопустимый перенос")
    if amount == 0:
        return
    P, D = fsum(p.values()), fsum(d.values())
    for i in p:
        w = x[i] + amount * (p[i] / P - d[i] / D)
        # Только защита границы после последней операции binary64
        target[i] = max(c[i], w) if x[i] > c[i] else min(c[i], max(0.0, w))


def decide(x, h, c, e, fee):
    require(
        len(x) == len(h) == len(c)
        and all(isfinite(q) and q >= 0 for q in (*x, *h, *c, e, fee)),
        "Доли",
    )
    cap = 0.1 * (1 - fee)
    base = sides(c, e, x)
    require(
        abs(FEE * fsum(base) - fee) <= EPS and fsum(c) + e <= 1 + EPS, "Комиссия и вход"
    )
    arms = {arm: list(x) for arm in ARMS}
    groups = {}
    for prefix, floor in (("", 0.0), ("dust_", 0.0001)):
        for side, sign in (("buy", 1), ("sell", -1)):
            ids = tuple(
                i
                for i, q in enumerate(x)
                if (q - c[i]) * sign > 0 and min(q, h[i]) > 0 and min(q, h[i]) >= floor
            )
            hist = rooms(x, h, c, cap, ids, side, "hist")
            equal = rooms(x, h, c, cap, ids, side, "equal")
            moved = min(hist[0], equal[0])
            groups[prefix + side] = dict(
                ids=ids, hist=hist[0], equal=equal[0], moved=moved
            )
            apply(arms[prefix + "hist"], x, c, hist, moved)
            apply(arms[prefix + "equal"], x, c, equal, moved)
            if not prefix:
                apply(arms["full"], x, c, hist, hist[0])
    for name, v in arms.items():
        require(
            all(0 <= a <= cap + EPS for a in v) and fsum(v) <= 0.8 * (1 - fee) + EPS,
            "Потолки",
        )
        require(abs(fsum(v) - fsum(x)) <= EPS, "Доля акций")
        require(
            all(abs(a - b) <= EPS for a, b in zip(sides(c, e, v), base, strict=True)),
            "Суммы сделок",
        )
        require(
            all(
                (z >= old if goal > old else z <= old if goal < old else z == old)
                for old, goal, z in zip(c, x, v, strict=True)
            ),
            "Смена стороны",
        )
        for side in ("buy", "sell"):
            group = groups[("dust_" if name.startswith("dust_") else "") + side]
            actual = fsum(abs(v[i] - x[i]) for i in group["ids"]) / 2
            target = (
                0.0
                if name == "base"
                else group["hist"]
                if name == "full"
                else group["moved"]
            )
            require(abs(actual - target) <= EPS, "Размер переноса")
    return {k: tuple(v) for k, v in arms.items()}, groups


def signal(row):
    job = row["job"]
    b = row["books"]["B"]
    c, e, x, h, fee = (
        tuple(b["c"]),
        b["e"],
        tuple(b["x"]),
        tuple(row["books"]["H"]["x"]),
        b["fee"],
    )
    goals, groups = decide(x, h, c, e, fee)
    return dict(
        day=job["day"],
        end=job["end"],
        ready=job["ready"],
        c=c,
        e=e,
        h=h,
        fee=fee,
        goals=goals,
        groups=groups,
    )


def walk(root):
    flow = previous.events(root, with_close=True, through=DAYS[N - 1])
    for i, day in enumerate(DAYS[:N]):
        kind, row = next(flow)
        require(
            kind == "signal"
            and row["job"]["day"] == day
            and row["job"]["end"] == DAYS[i + 1],
            "Календарь",
        )
        pending = signal(row)
        kind, closed = next(flow)
        require(
            kind == "close"
            and closed["day"] == day
            and closed["end"] == pending["end"],
            "Закрытие",
        )
        actual = tuple(closed["actual"])
        require(all(v is not None and isfinite(v) for v in actual), "Пропуск исхода")
        growth = {
            arm: fsum(
                (
                    1 - pending["fee"],
                    *(q * r for q, r in zip(target, actual, strict=True)),
                )
            )
            for arm, target in pending["goals"].items()
        }
        require(all(isfinite(v) and v > 0 for v in growth.values()), "Множитель")
        require(
            abs(growth["base"] - closed["books"]["B"]["multiplier"]) <= EPS,
            "Исходный счет B",
        )
        yield dict(**pending, r=actual, g=growth)
    require(next(flow, None) is None, "Граница истории")
