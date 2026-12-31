"""Из исходных портфелей и условных цен сигнала в целые заявки"""

from collections import Counter, defaultdict
from fractions import Fraction as Q
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from r127 import feed as market
from r127.results.sol_3.api import units
from r132 import feed as archive
from r134 import feed as frozen
from r145 import feed as accounts
from r149 import feed as previous

BOOKS, KEEP, require = previous.BOOKS, previous.KEEP, previous.require
F = Q(1, 1000)
ARMS = ("K", "J")
USABLE = ("FULL", "PARTIAL")
ANCHOR = archive.LATE
DAYS = previous.DAYS[previous.DAYS.index(ANCHOR) + 1 : -1]
CHECKS = ("free", "due", "remaining", "issuer", "stocks")


def roster(signal):
    members = signal["members"]
    counts = Counter(m["cusip"] for m in members.values() if m["cusip"])
    unique = {
        m["cusip"]: m["permno"]
        for m in members.values()
        if m["cusip"] and counts[m["cusip"]] == 1
    }
    return unique


def quote(rows, anchor, sec, days):
    """Цена одной неизменившейся единицы к закрытию сигнала"""
    tape = units(anchor, sec, days, rows)
    if any(v["basis"] != "OK" or v["factor"] != 1 for v in tape.values()):
        return None, "BASIS"
    if tape[days[0]]["valuation"] is None:
        return None, "ENTRY"
    value = tape[days[-1]]["valuation"]
    return (Q(str(value)), "OK") if value is not None else (None, "MARK")


def quotes(prior, current, frame, keys):
    anchor, day = prior["day"], current["day"]
    require((frame["start"], frame["day"]) == (anchor, day), "Дата отметок")
    span = frame["span"]
    require(
        len(span) >= 2
        and span[0] == anchor
        and span[-1] == day
        and list(span) == sorted(set(span)),
        "Календарь отметок",
    )
    old, now = roster(prior), roster(current)
    members = current["members"]
    wanted = {members[k]["cusip"] for k in keys}
    streams = defaultdict(list)
    for r in frame["nominal"]:
        require(anchor < r["date"] <= day, "Будущая или несвоевременная цена")
        if r["anchor"] == anchor and r["security_id"] in wanted:
            streams[r["security_id"]].append(r)
    result = []
    for key in keys:
        sec = members[key]["cusip"]
        if not sec or sec not in now or sec not in old:
            value = None, "IDENTITY"
        elif old[sec] and now[sec] and old[sec] != now[sec]:
            value = None, "CONFLICT"
        elif sec not in streams:
            value = None, "NO_PATH"
        else:
            value = quote(streams[sec], anchor, sec, span[1:])
        result.append(value)
    return tuple(result)


def mark(row, n):
    """Номиналы в долях V при известной цене каждой ненулевой позиции"""
    values = []
    for i, z in zip(n, row["z"], strict=True):
        require(
            type(i) is int and i >= 0 and (not i or z is not None),
            "Количество или цена",
        )
        values.append(i * z if i else Q(0))
    return tuple(values)


def proposal(row, q):
    require(len(q) == len(row["c"]) and all(v >= 0 for v in q), "Размер цели")
    missing = sum(x > 0 and z is None for x, z in zip(q, row["z"], strict=True))
    status = "FULL"
    if not row["ready"]:
        status = "INACTIVE"
    elif None in row["m"]:
        status = "UNKNOWN"
    elif missing:
        status = "PARTIAL"
    n = (
        tuple(x // z if z is not None else 0 for x, z in zip(q, row["z"], strict=True))
        if status in USABLE
        else None
    )
    return dict(status=status, q=q, n=n, missing=missing)


def prepare(src, marks):
    """Сформировать условные остатки и два плана на одной базе счета"""
    V = src["history"][-1]
    require(V > 0 and len(marks) == len(src["c"]), "Размер состояния")
    require(
        all(
            (p is None and why != "OK") or (p is not None and why == "OK" and p > 0)
            for p, why in marks
        ),
        "Цена",
    )
    z = tuple(p / V if p is not None else None for p, _ in marks)
    m = tuple(
        v // unit if unit is not None else (None if v else 0)
        for v, unit in zip(src["c"], z, strict=True)
    )
    row = {k: src[k] for k in ("day", "book", "ready", "c", "e", "due", "remaining")}
    row.update(V=V, z=z, m=m, reason=tuple(why for _, why in marks))
    row["residue"] = (
        None if None in m else sum(src["c"], Q(0)) - sum(mark(row, m), Q(0))
    )
    base = src["plans"][0]
    row["plans"] = {
        arm: proposal(row, base[key]["q"])
        if base
        else dict(status="STOP", q=None, n=None, missing=None)
        for arm, key in (("K", "simple"), ("J", "best"))
    }
    return row


def scale(row, n, t):
    """Сокращать только положительную часть заявки, сохранять продажи"""
    require(isinstance(t, Q) and 0 <= t <= 1, "Множитель")
    return tuple(
        min(a, b) + (max(0, b - a) * t) // 1 for a, b in zip(row["m"], n, strict=True)
    )


def scores(row, n, *, short=True):
    """Худшие запасы на заданном целочисленном пакете при неизменной цене"""
    held = mark(row, row["m"])
    q = mark(row, n)
    buys = sum((max(Q(0), b - a) for a, b in zip(held, q, strict=True)), Q(0))
    sales = sum((max(Q(0), a - b) for a, b in zip(held, q, strict=True)), Q(0))
    fee = F * (row["e"] + sales + buys)
    free = 1 - row["e"] - sum(held, Q(0)) - (1 + F) * buys
    extra = tuple(
        z if short and m > v else Q(0)
        for z, m, v in zip(row["z"], row["m"], n, strict=True)
    )
    worst = tuple(x + y for x, y in zip(q, extra, strict=True))
    stock = sum(worst, Q(0))
    net = 1 - fee + F * sum(extra, Q(0))
    cash = net - stock
    rest = KEEP * (stock - max(worst, default=Q(0)))
    issuer = min(
        ((1 - fee + F * y) / 10 - x for x, y in zip(worst, extra, strict=True)),
        default=(1 - fee) / 10,
    )
    margins = (
        free,
        cash + rest - row["due"],
        cash + (1 - F) * rest - row["remaining"],
        issuer,
        4 * net / 5 - stock,
    )
    return dict(zip(CHECKS, margins, strict=True))


def walk(root):
    """Сигнальные отметки и цели без текущего исхода и данных следующей сессии"""
    root = Path(root)
    stream = iter(archive.signals(root, first=ANCHOR, through=DAYS[-1]))
    prices = iter(market.pack("nominal", DAYS, root.parent / "r127"))
    calendar = market.sessions(DAYS[-1])
    pos = {day: i for i, day in enumerate(calendar)}
    prior = next(stream)
    require(prior["day"] == ANCHOR, "Первый якорь")
    histories = {b: [] for b in BOOKS}
    count = 0
    for signal in frozen.signals(root, through=DAYS[-1]):
        job = signal["job"]
        original = accounts.decisions(signal, histories)
        if job["day"] <= ANCHOR:
            continue
        fixed = [previous.prepare(r) for r in original]
        current = next(stream)
        require(
            current["day"] == job["day"] == DAYS[count], "Последовательность сигналов"
        )
        span = calendar[pos[prior["day"]] : pos[current["day"]] + 1]
        frame = dict(
            start=prior["day"], day=current["day"], span=span, nominal=next(prices)
        )
        marks = quotes(prior, current, frame, job["keys"])
        for src in fixed:
            yield prepare(src, marks)
        prior = current
        count += 1
    require(
        count == len(DAYS)
        and next(prices, None) is None
        and next(stream, None) is None,
        "Границы",
    )
