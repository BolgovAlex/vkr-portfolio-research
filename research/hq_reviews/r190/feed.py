"""Опубликованные сводки США, месяцы с прямыми подстановками и их границы."""

import csv
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BOOKS = ("H", "B", "M", "E")
SCOPES = ("STRICT", "FLAT")
INPUTS = tuple(
    "research/hq_reviews/" + f
    for f in (
        "r183/acceptance/output/calendar.csv",
        "r132/results/astra/output/calendar.csv",
        "r132/results/astra/output/books.csv",
        "r133/results/sol_2/output/years.csv",
        "r133/results/sol_2/output/horizons.csv",
        "r141/results/sol_2/output/risk.csv",
        "r141/results/sol_2/output/phase_counts.csv",
        "r141/results/sol_1/output/limits.csv",
        "r141/results/sol_1/output/windows.csv",
    )
)


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def typed(name, integers, decimals="", flags=""):
    rows = read(HERE / "shared" / name)
    for row in rows:
        for key in integers.split():
            row[key] = int(row[key])
        for key in decimals.split():
            row[key] = D(row[key])
        for key in flags.split():
            row[key] = {"True": True, "False": False}[row[key]]
    return rows


def months():
    return typed("months.csv", "step", flags="ready strict H B M E")


def risks():
    return {
        r["book"]: r
        for r in typed(
            "risk.csv", "windows above_25 drawdowns", "es_pct annual_turnover_pct"
        )
    }


def accounts():
    out = {b: {} for b in BOOKS}
    for r in typed(
        "accounts.csv", "months substitutions", "nav_usd fees_usd turnover max_drawdown"
    ):
        out[r["book"]][r["scope"]] = r
    return out


def phases():
    return typed("phases.csv", "phase windows above_25")
