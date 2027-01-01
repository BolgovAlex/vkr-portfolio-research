"""Сигналы до исхода и зафиксированный порядок двух этапов покупки"""

from fractions import Fraction as Q
from hashlib import sha256
import json
from math import lcm
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r170 import feed as previous
from r170.feed import require, F, BUDGET, BOOKS, LAWS, ZERO, ONE

LIMIT = 4096
STATES = ("BASE", "ROUTE", "STOP", "UNKNOWN")


def intersect(laws, budget):
    """Целые потери и бюджет в одной единице, общий порог по двум законам"""
    lower = None
    upper = (budget, 1)
    for law in laws:
        n = len(law)
        require(n > 0, "Пустой прогноз")
        total = 0
        for k, x in enumerate(sorted(law, reverse=True), 1):
            total += x
            a = n - 20 * k
            b = n * budget - 20 * total
            if a == 0:
                if b < 0:
                    return False
            elif a > 0:
                if b * upper[1] < a * upper[0]:
                    upper = (b, a)
            elif lower is None or (-b) * lower[1] > (-a) * lower[0]:
                lower = (-b, -a)
            if lower is not None and lower[0] * upper[1] > upper[0] * lower[1]:
                return False
    return True


def parts(book, leg):
    require(
        leg in (0, 1) and book["status"] == "PROP" and book["chosen"] == book["prop"],
        "Платеж R170",
    )
    p = book["chosen"]
    if leg == 0:
        return (ZERO,) * len(p), p
    return p, tuple(d - x for d, x in zip(book["d"], p, strict=True))


def ordered(change):
    return tuple(
        sorted(
            (i for i, v in enumerate(change) if v > 0), key=lambda i: (-change[i], i)
        )
    )


class Stage:
    """Бит j отмечает покупку бумаги order[j]. Цены и сценарии фиксированы"""

    def __init__(self, book, paths, leg):
        self.base, self.change = parts(book, leg)
        self.order = ordered(self.change)
        self.full = (1 << len(self.order)) - 1
        start = previous.partial(book, self.base)
        end = previous.partial(book, previous.add(self.base, self.change))
        require(end["cash"] + (end["due"] if leg else ZERO) >= 0, "Оплата")
        n = len(paths[LAWS[0]])
        scenarios = paths[LAWS[0]] + paths[LAWS[1]]
        require(
            len(scenarios) == 2 * n > 0
            and all(len(r) == len(self.change) for r in scenarios),
            "Размер прогнозов",
        )
        # Два общих знаменателя дают целые суммы при любом частичном наборе
        units = lcm(
            BUDGET.denominator,
            book["S"].denominator,
            *(x.denominator for x in start["y"] + self.change + self.base),
        )
        rates = lcm(F.denominator, *(v.denominator for r in scenarios for v in r))
        self.n = n
        self.scale = units * rates
        self.budget = self.scale * BUDGET.numerator // BUDGET.denominator
        rate = F.numerator * (rates // F.denominator)
        cost = rate * int((book["S"] + sum(self.base, ZERO)) * units)
        pos = [int(v * units) for v in start["y"]]
        table = [
            tuple(v.numerator * (rates // v.denominator) for v in r) for r in scenarios
        ]
        self.initial = tuple(
            cost - sum(v * x for v, x in zip(pos, r, strict=True)) for r in table
        )
        amounts = [int(v * units) for v in self.change]
        self.increments = tuple(
            tuple(amounts[i] * (rate - r[i]) for r in table) for i in self.order
        )
        self.cache = {}

    def purchases(self, mask):
        require(0 <= mask <= self.full, "Маска")
        p = list(self.base)
        for j, i in enumerate(self.order):
            if mask >> j & 1:
                p[i] += self.change[i]
        return tuple(p)

    def losses(self, mask):
        require(0 <= mask <= self.full, "Маска")
        terms = [self.initial]
        while mask:
            bit = mask & -mask
            terms.append(self.increments[bit.bit_length() - 1])
            mask -= bit
        v = tuple(map(sum, zip(*terms, strict=True)))
        return v[: self.n], v[self.n :]

    def safe(self, mask):
        if mask not in self.cache:
            self.cache[mask] = intersect(self.losses(mask), self.budget)
        return self.cache[mask]


def resolve(states):
    for status in ("STOP", "UNKNOWN", "ROUTE", "BASE"):
        if status in states:
            return status
    raise ValueError("Статус")


def panel(root):
    root = Path(root)
    raw = (root.parent / "r171" / "routes.json").read_bytes()
    require(
        sha256(raw).hexdigest() == (HERE / "local.sha256").read_text().split()[0],
        "Версия порядка",
    )
    rows = previous.panel(root)
    for r, plans in zip(rows, json.loads(raw), strict=True):
        require(
            "actual" not in r
            and set(r["books"]) == set(plans) == (set(BOOKS) if r["ready"] else set()),
            "Календарь",
        )
        for key, b in r["books"].items():
            route = plans[key]
            legs = route["legs"]
            require(
                len(legs) == 2
                and route["status"] == resolve([p["status"] for p in legs]),
                "Статус пакета",
            )
            for j, plan in enumerate(legs):
                base = ordered(parts(b, j)[1])
                state = plan["status"]
                require(state in STATES and 0 <= plan["extra"] <= LIMIT, "Бюджет")
                order = plan["order"]
                if state in ("BASE", "ROUTE"):
                    require(
                        sorted(order) == sorted(base)
                        and (tuple(order) == base) == (state == "BASE"),
                        "Порядок",
                    )
                else:
                    require(order is None, "Запрет подачи")
            require((route["omit"] is None) == (not any(b["chosen"])), "Пропуск")
            b["route"] = route
    return rows
