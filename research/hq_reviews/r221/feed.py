"""Годовые оценки четырех портфелей США без повторного запуска стратегии"""

import csv
import json
from datetime import date
from decimal import Decimal as D, localcontext
from hashlib import sha256
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
INPUTS = (
    "research/hq_reviews/r133/results/sol_2/output/years.csv",
    "research/hq_reviews/r220/acceptance/output/accounts.csv",
)
BOOKS = ("H", "B", "M", "E")
GRID = ("1", "1.10", "1.25", "1.50", "2", "3")
LIMIT = "0.25"


def require(ok, label):
    if not ok:
        raise ValueError(f"STOP {label}")


def build(rows, accounts):
    src = {(r["book"], int(r["year"])): r for r in rows}
    keys = {(k, y) for k in BOOKS for y in range(1997, 2022)}
    require(len(rows) == len(keys) and set(src) == keys, "year keys")
    end = {a["book"]: a for a in accounts if a["window"] == "FLAT"}
    require(
        len(accounts) == 8
        and set(end) == set(BOOKS)
        and len({(a["book"], a["window"]) for a in accounts}) == 8,
        "accounts",
    )
    books = {}
    for k in BOOKS:
        prev, amount = "1996-12-31", "100000.0"
        seq = []
        for y in range(1997, 2022):
            r = src[k, y]
            dt = date.fromisoformat(r["end"])
            label = f"{k} {y}"
            require(
                r["start"] == prev
                and dt.year == y
                and dt.month == 12
                and 29 <= dt.day <= 31
                and r["end"] == src["H", y]["end"],
                "date " + label,
            )
            strict = 12 if y <= 2018 else 6 if y == 2019 else 0
            ready, cash, sub = (
                int(r[t]) for t in ("ready_months", "cash_rule_months", "substitutions")
            )
            require(
                r["status"] == ("STRICT" if y <= 2018 else "FLAT")
                and int(r["months"]) == 12
                and int(r["strict_months"]) == strict
                and int(r["flat_months"]) == 12 - strict,
                "scope " + label,
            )
            require(
                ready + cash == 12
                and min(ready, cash, sub) >= 0
                and (y in (2019, 2021) or sub == 0),
                "coverage " + label,
            )
            o, c = D(r["nav_open_usd"]), D(r["nav_usd"])
            require(o == D(amount) and c.is_finite() and c > 0, "NAV " + label)
            with localcontext() as ctx:
                ctx.prec = 50
                require(
                    abs(c / o - 1 - D(r["annual_return"])) < D("1e-14"),
                    "return " + label,
                )
            seq.append(
                dict(
                    year=y,
                    start=prev,
                    end=r["end"],
                    open_usd=r["nav_open_usd"],
                    close_usd=r["nav_usd"],
                    ready=ready,
                    cash=cash,
                    substitutions=sub,
                )
            )
            prev, amount = r["end"], r["nav_usd"]
        a = end[k]
        require(
            a["start"] == "1996-12-31"
            and a["end"] == prev
            and a["months"] == "300"
            and a["version"] == "R131"
            and a["status"] == "OK"
            and a["units"] == "weights"
            and a["fee_bp"] == "3"
            and D(a["nav_usd"]) == D(amount),
            "R220 " + k,
        )
        require(sum(x["ready"] for x in seq) == 235, "ready " + k)
        books[k] = seq
    require(
        sum(x["substitutions"] for seq in books.values() for x in seq) == 17,
        "substitutions",
    )
    return tuple(
        dict(
            id=name,
            years=n,
            months=12 * n,
            start="1996-12-31",
            end=books["H"][n - 1]["end"],
            fee_bp=3,
            books={k: [r.copy() for r in books[k][:n]] for k in BOOKS},
        )
        for name, n in (("STRICT", 22), ("FLAT", 25))
    )


def cases():
    identity = json.loads((HERE / "shared/identity.json").read_text(encoding="utf-8"))[
        "sha256"
    ]
    tables = []
    for path in INPUTS:
        f = ROOT / path
        require(sha256(f.read_bytes()).hexdigest() == identity[path], "input " + path)
        with f.open(newline="", encoding="utf-8") as handle:
            tables.append(list(csv.DictReader(handle, strict=True)))
    return build(*tables)
