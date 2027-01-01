"""Сохраненные годовые оценки R133. Все отношения точны для чисел в CSV"""

import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from functools import lru_cache
from math import prod
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "r133/results"
BOOKS = "HBME"
PAIRS = ("H-M", "B-H", "B-M", "H-E", "B-E", "M-E")
HORIZONS = (270, 264, 300)
YEARS = range(1997, 2022)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


@dataclass(frozen=True)
class Leg:
    book: str
    start: str
    end: str
    months: int
    opening: Q
    closing: Q
    ready: int
    active: int
    substitutions: int
    fees: Q | None
    exits: Q | None
    phase: str

    @property
    def factor(self):
        return self.closing / self.opening


@dataclass(frozen=True)
class Period:
    left: Leg
    right: Leg

    @property
    def year(self):
        return int(self.left.end[:4])

    @property
    def months(self):
        return self.left.months

    @property
    def ratio(self):
        return self.left.factor / self.right.factor


def sign(r):
    return int(r > 1) - int(r < 1)


def total(series):
    require(bool(series), "Пустой период")
    return prod((p.ratio for p in series), start=Q(1))


def exact(r):
    return r.numerator, r.denominator


def log_bp(r, months=1):
    """Только показ. Знак определяет sign по исходному отношению"""
    require(r > 0 and months > 0, "Логарифм")
    with localcontext() as c:
        c.prec = 60
        return format(
            (Decimal(r.numerator) / r.denominator).ln() * 10000 / months, ".8f"
        )


def read_csv(path, keys):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.DictReader(src)
        require(
            reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
            "Заголовок",
        )
        out = {}
        for row in reader:
            key = tuple(row[k] for k in keys)
            require(
                key not in out and None not in row and None not in row.values(),
                "Структура CSV",
            )
            out[key] = row
        return out


def _leg(row):
    x = Leg(
        row["book"],
        row["start"],
        row["end"],
        int(row["months"]),
        Q(row["nav_open_usd"]),
        Q(row["nav_usd"]),
        int(row["ready_months"]),
        int(row["active_months"]),
        int(row["substitutions"]),
        Q(row["fees_usd"]),
        Q(row["exit_usd"]),
        row["status"],
    )
    require(
        min(x.opening, x.closing) > 0 and min(x.fees, x.exits, x.substitutions) >= 0,
        "Остаток",
    )
    require(
        0 <= x.ready <= 12
        and 0 <= x.active <= 12
        and x.ready + int(row["cash_rule_months"]) == 12
        and x.active + int(row["cash_months"]) == 12,
        "Календарь допуска",
    )
    return x


@lru_cache(maxsize=1)
def _load():
    years = read_csv(ROOT / "sol_2/output/years.csv", ("book", "year"))
    ends = read_csv(ROOT / "sol_2/output/horizons.csv", ("book", "scope"))
    gates = read_csv(ROOT / "astra/output/years.csv", ("year",))
    require(
        set(years) == {(b, str(y)) for b in BOOKS for y in YEARS}
        and set(gates) == {(str(y),) for y in YEARS}
        and set(ends) == {(b, s) for b in BOOKS for s in ("STRICT", "FLAT")},
        "Ключи R133",
    )
    out = {}
    for b in BOOKS:
        blocks = []
        day = "1996-12-31"
        capital = Q(100000)
        for y in YEARS:
            r = years[b, str(y)]
            leg = _leg(r)
            end = date.fromisoformat(leg.end)
            require(
                leg.opening == capital
                and leg.start == day
                and leg.months == 12
                and (end.year, end.month) == (y, 12),
                "Стык лет",
            )
            require(leg.ready == int(gates[(str(y),)]["ready"]), "Признак допуска")
            require(
                leg.phase == ("STRICT" if y <= 2018 else "FLAT")
                and int(r["strict_months"])
                == (12 if y <= 2018 else 6 if y == 2019 else 0),
                "Граница продолжения",
            )
            require(y >= 2019 or leg.substitutions == 0, "Подстановка до июля 2019")
            day, capital = leg.end, leg.closing
            blocks.append(leg)
        out[b, 300] = tuple(blocks)
        out[b, 264] = tuple(blocks[:22])
        q = ends[b, "STRICT"]
        ready = int(q["ready_months"]) - sum(r.ready for r in blocks[:22])
        active = int(q["active_months"]) - sum(r.active for r in blocks[:22])
        require(
            0 <= ready <= 6 and 0 <= active <= 6 and q["end"] == "2019-06-28",
            "Первое полугодие",
        )
        half = Leg(
            b,
            blocks[21].end,
            q["end"],
            6,
            blocks[21].closing,
            Q(q["nav_usd"]),
            ready,
            active,
            0,
            None,
            None,
            "STRICT",
        )
        out[b, 270] = out[b, 264] + (half,)
        for horizon, scope in ((270, "STRICT"), (300, "FLAT")):
            t = ends[b, scope]
            legs = out[b, horizon]
            require(
                t["start"] == legs[0].start
                and t["end"] == legs[-1].end
                and Q(t["nav_open_usd"]) == legs[0].opening
                and Q(t["nav_usd"]) == legs[-1].closing > 0
                and int(t["months"]) == horizon == sum(r.months for r in legs)
                and int(t["substitutions"]) == sum(r.substitutions for r in legs)
                and int(t["ready_months"]) == sum(r.ready for r in legs)
                and int(t["active_months"]) == sum(r.active for r in legs),
                "Горизонт",
            )
    return out


def series(pair, horizon):
    require(pair in PAIRS and horizon in HORIZONS, "Контраст или горизонт")
    a, b = pair.split("-")
    data = _load()
    result = tuple(
        Period(x, y) for x, y in zip(data[a, horizon], data[b, horizon], strict=True)
    )
    require(
        all(
            (p.left.start, p.left.end, p.left.ready, p.left.phase)
            == (p.right.start, p.right.end, p.right.ready, p.right.phase)
            for p in result
        ),
        "Несопоставимые ключи",
    )
    return result


def cases():
    for horizon in HORIZONS:
        for pair in PAIRS:
            yield pair, horizon, series(pair, horizon)
