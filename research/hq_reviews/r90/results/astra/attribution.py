"""Архивные разности и их точные аффинные представления"""

import csv
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from operator import itemgetter
from typing import cast

KEY = ("year", "period", "signal", "start", "end")
key = itemgetter(*KEY)
YEARS = ("2019", "2020", "2021")
PAIRS = ("B-H", "H-M", "B-M")
FIELDS = ("observed_diff", "exposure", "selection", "projected_diff", "fee_diff", "residual")
TERMS = (*FIELDS, "net", "before_fee")
VARIABLE = ("exposure", "selection", "projected_diff", "net", "residual")


def check(ok, message):
    if not ok:
        raise ValueError(f"STOP: {message}")


def decimal(x):
    return Decimal(x.numerator) / Decimal(x.denominator)


def log_factor(a, b):
    check(min(a, b) > -1, "nonpositive NAV")
    if a == b:
        return decimal(1/(1+a))
    with localcontext() as ctx:
        ctx.prec += 35
        ratio = (1+a)/(1+b)
        return decimal(ratio).ln() / decimal(a-b)


def read(path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if path.name == "outside.csv":
            check(reader.fieldnames == [*KEY, "security_id", "q_H", "q_B", "q_M"], "outside schema")
        return list(reader)


def load(shared):
    accounts, holdings = defaultdict(dict), defaultdict(dict)
    for r in read(shared/"accounts.csv"):
        r["period"] = int(r["period"])
        k, m = key(r), r["model"]
        check(m in ("H", "B", "M") and m not in accounts[k], k)
        for f in ("nav_start_usd", "nav_end_usd", "exit_fee_usd"):
            r[f] = Q(r[f])
        check(min(r["nav_start_usd"], r["nav_end_usd"]) > 0 and r["exit_fee_usd"] >= 0, k)
        accounts[k][m] = r
    for r in read(shared/"positions.csv"):
        r["period"], r["ordinal"] = int(r["period"]), int(r["ordinal"])
        k, i = key(r), r["ordinal"]
        check(i not in holdings[k] and r["security_id"], k)
        for m in "HBM":
            r["q_"+m] = int(r["q_"+m])
            check(r["q_"+m] >= 0, k)
        for f in ("entry_cents", "exit_cents", "accrued_usd", "outcome"):
            r[f] = Q(r[f]) if r[f] else None
        e, x, d, y = (r[f] for f in ("entry_cents", "exit_cents", "accrued_usd", "outcome"))
        if r["status"] == "CONDITIONAL":
            check(None not in (e, x, d, y) and e > 0 and x >= 0 and d >= 0
                  and (x-e+100*d)/e == y, f"outcome {k} {i}")
        else:
            check(r["status"] == "UNKNOWN" and y is None and r["first_problem"], k)
        holdings[k][i] = r
    check(not read(shared/"outside.csv"), "unexpected outside position")
    check(accounts.keys() == holdings.keys() and len(accounts) == 33, "periods")
    expected = [(y, p) for y in YEARS for p in range(1, 12)]
    check([k[:2] for k in sorted(accounts)] == expected, "calendar")
    previous = {}
    dataset = {}
    for k in sorted(accounts):
        books, rows = accounts[k], holdings[k]
        check(set(books) == set("HBM") and set(rows) == set(range(1, 17)), f"missing row {k}")
        check(len({r["security_id"] for r in rows.values()}) == 16, k)
        signal, start, end = map(date.fromisoformat, k[2:])
        check(signal < start < end and start.year == end.year == int(k[0]), k)
        check(len({t["transitions"] for t in books.values()}) == 1, k)
        for m, account in books.items():
            check(int(account["transitions"]) > 0 and int(account["positions"]) ==
                  sum(r["q_"+m] > 0 for r in rows.values()), k)
            if k[1] > 1:
                check(previous[m] == (start, account["nav_start_usd"]), f"chain {k}")
            previous[m] = end, account["nav_end_usd"]
        dataset[k] = books, [rows[i] for i in sorted(rows)]
    return dataset


@dataclass
class Form:
    """Значение при всех r = −1 и коэффициенты при z = 1 + r ≥ 0"""
    base: Q
    slopes: dict[str, Q] = field(default_factory=dict)

    @property
    def point(self):
        return None if self.slopes else self.base

    def add(self, other):
        coeff = self.slopes.copy()
        for v, c in other.slopes.items():
            coeff[v] = coeff.get(v, Q()) + c
        return Form(self.base + other.base, {v: c for v, c in coeff.items() if c})

    def times(self, factor):
        return Form(self.base * factor, {v: factor*c for v, c in self.slopes.items() if c*factor})

    def value(self, z):
        return self.base + sum(c*z.get(v, Q()) for v, c in self.slopes.items())

    def ends(self):
        lo = "-INF" if any(c < 0 for c in self.slopes.values()) else self.base
        hi = "+INF" if any(c > 0 for c in self.slopes.values()) else self.base
        return lo, hi


def variation(row, a, b, na, nb):
    quantity_gap = Q(row["q_"+a], 1)/na - Q(row["q_"+b], 1)/nb
    if not quantity_gap:
        return Q()
    e = row["entry_cents"]
    return None if e is None or e <= 0 else quantity_gap*e/100


def variable_id(row):
    return f"{row['year']}.{row['period']}.{row['ordinal']}"


def linear(rows, coefficients):
    total = Q()
    slopes = {}
    for r, c in zip(rows, coefficients, strict=True):
        if c is None:
            return None
        if not c:
            continue
        if r["status"] == "CONDITIONAL":
            total += c*r["outcome"]
        elif (r["status"] == "UNKNOWN" and r["entry_cents"] is not None
              and r["entry_cents"] > 0 and r["exit_cents"] is not None and r["exit_cents"] >= 0
              and r["security_id"] and r["first_problem"]):
            total -= c
            slopes[variable_id(r)] = c
        else:
            return None
    return Form(total, slopes)


def analyze(books, rows, pair):
    a, b = pair.split("-")
    na, nb = (books[m]["nav_start_usd"] for m in (a, b))
    ra, rb = books[a]["nav_end_usd"]/na-1, books[b]["nav_end_usd"]/nb-1
    fa, fb = books[a]["exit_fee_usd"]/na, books[b]["exit_fee_usd"]/nb
    fee = fa - fb
    gaps = [variation(r, a, b, na, nb) for r in rows]
    projected = linear(rows, gaps)
    exposure = selection = gap = None
    if None not in gaps:
        defined = cast(list[Q], gaps)
        gap = sum(defined, Q())
        alpha = gap/16
        exposure = linear(rows, [alpha]*16)
        selection = linear(rows, [d-alpha for d in defined])
        if exposure is not None and selection is not None:
            check(exposure.add(selection) == projected, "exposure plus selection")
    net = projected.add(Form(-fee)) if projected is not None else None
    residual = Form(ra-rb+fee).add(projected.times(-1)) if projected is not None else None
    if net is not None and residual is not None:
        check(net.add(residual) == Form(ra-rb), "return bridge")
    forms = dict(observed_diff=Form(ra-rb), exposure=exposure, selection=selection,
                 projected_diff=projected, fee_diff=Form(fee), residual=residual, net=net,
                 before_fee=Form(ra-rb+fee))
    return dict(zip(KEY, key(rows[0])), pair=pair, r1=ra, r2=rb, gap=gap,
                factor=log_factor(ra, rb), forms=forms, before_ratio=(1+ra+fa)/(1+rb+fb))


def average(forms):
    result = Form(Q())
    for f in forms:
        if f is None:
            return None
        result = result.add(f)
    return result.times(Q(1, len(forms)))
