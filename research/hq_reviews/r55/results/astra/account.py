"""Денежные коэффициенты на сохраненных лотах США"""

import csv
import json
from dataclasses import dataclass
from fractions import Fraction as Q
from hashlib import sha256
from io import StringIO
from pathlib import Path

SCOPE = "PREFIX_R25_R33"
PREP = "PREPARATION_ONLY"
MODELS = ("B", "H", "M")
PAIRS = ("B-H", "H-M", "B-M")
FEES = (0, 3, 5, 10, 25, 50)
DATES = ("2019-12-31", "2020-01-31", "2020-02-28")
EXEC = ("2020-01-02", "2020-02-03")
PIN = "350d697db9e0302b49bd9148d2f8deec645bb1f810ac084307c54b184a7d69b9"


def check(ok, detail):
    if not ok:
        raise ValueError(f"STOP: {detail}")


def inputs(root):
    raw = Path(__file__).with_name("inputs.json").read_bytes()
    check(sha256(raw).hexdigest() == PIN, "inputs.json")
    config = json.loads(raw)
    handoff = "research/hq_reviews/r55/inputs/handoff.sha256"
    files = {handoff: config["protocol"][handoff], **config["inputs"]}
    counts = {"days": 123, "trades": 64, "positions": 120, "next_buys": 27}
    tables = {}
    for rel, digest in files.items():
        path = root / rel
        check(path.is_file(), rel)
        data = path.read_bytes()
        check(sha256(data).hexdigest() == digest, rel)
        if path.stem in counts:
            rows = list(csv.DictReader(StringIO(data.decode("utf-8"))))
            scope = PREP if path.stem == "next_buys" else SCOPE
            check(len(rows) == counts[path.stem], rel)
            check(all(r["scope"] == scope and r["model"] in MODELS for r in rows), rel)
            tables[path.stem] = rows
    return tables


@dataclass(frozen=True)
class Line:
    """Миллионные USD, a - b u"""
    a: int
    u: int

    def __call__(self, b):
        return self.a - self.u * b

    @property
    def limit(self):
        return Q(self.a, self.u)


@dataclass(frozen=True)
class Book:
    jan: Line
    feb: Line
    reserves: tuple[Line, ...]

    @property
    def cap(self):
        return min(r.limit for r in self.reserves[:2])


def book(tables, model):
    days = {r["date"]: r for r in tables["days"] if r["model"] == model}
    trades = [r for r in tables["trades"] if r["model"] == model]
    check(len(days) == 41 and int(days[DATES[0]]["nav_micro"]) == 100_000_000_000, model)
    check({(t["signal"], t["execution"]) for t in trades} == set(zip(DATES, EXEC)), "dates")
    for date in (EXEC[0], DATES[1], EXEC[1], DATES[2]):
        holdings = sum(int(p["shares"]) * int(p["cents"]) * 10000 for p in tables["positions"]
                       if p["model"] == model and p["date"] == date)
        check(holdings == int(days[date]["equity_micro"]), date)
    for r in days.values():
        check(sum(int(r[k + "_micro"]) for k in ("cash", "pending", "rights", "equity"))
              == int(r["nav_micro"]), "NAV")
    u = sales = 0
    nav, margins = [], []
    for i, date in enumerate(DATES):
        day = days[date]
        check(int(day["pending_micro"]) == 0, date)
        if i:
            nav.append(Line(int(day["nav_micro"]) + 3 * u, u))
        limit = executed = 0
        if i < 2:
            for t in trades:
                if t["signal"] != date:
                    continue
                q, p, lmt = (int(t[k]) for k in ("signed_qty", "price_cents", "limit_cents"))
                check(q and p > 0 and q * (p - lmt) <= 0, t["security_id"])
                check(3 * abs(q) * p == int(t["commission_micro"]), "fee")
                executed += abs(q) * p
                limit += max(q, 0) * lmt
                sales += max(-q, 0) * p
        else:
            for r in tables["next_buys"]:
                if r["model"] == model:
                    check(r["submission"] == "STOP" and int(r["quantity"]) > 0, "preparation")
                    limit += int(r["quantity"]) * int(r["limit_cents"])
        check(limit > 0, date)
        margins.append(Line(int(day["cash_micro"]) + 3 * u - 10000 * limit, u + limit))
        u += executed
    check(sales * 9997 == sum(int(r["released_sales_micro"]) for r in days.values()), "sales")
    check(all(line(50) > 0 for line in nav), "positive NAV")
    return Book(nav[0], nav[1], tuple(margins))


def load_books(root):
    tables = inputs(root)
    return {m: book(tables, m) for m in MODELS}


def status(books, pair, b, control=None):
    if control is None:
        control = b
    funded = b <= books[pair[0]].cap and control <= books[pair[2]].cap
    return "FIXED" if funded else "PRO_FORMA"
