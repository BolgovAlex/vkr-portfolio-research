"""Три разных опыта. Все суммы в USD, все ставки в исходной шкале."""

import csv
from decimal import Decimal as D
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
M03 = "research/completion/m03_s01_monthly_replay_r2/"
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r133/results/sol_2/output/horizons.csv",
        "r133/results/sol_2/output/years.csv",
        "r179/acceptance/output/journal.csv",
        "r179/acceptance/output/positions.csv",
        "r180/feed.py",
        "r180/acceptance/output/s01.csv",
    )
) + tuple(
    M03 + n
    for n in (
        "comparison.json",
        "gamma_1.json.gz",
        "gamma_3.json.gz",
        "gamma_10.json.gz",
    )
)
BOOKS = {
    "R67": ("H", "B", "M"),
    "M03": ("H", "M1", "M3", "M10"),
    "R133": ("H", "B", "M", "E"),
}
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
TEXT = "panel book date phase signal start end scope drawdown_peak drawdown_trough pair verdict limits_met adaptive_var".split()
INTEGER = "point months full_calendar_years ready_months cash_rule_months active_months cash_months strict_months flat_months substitutions exits intervals opposite_dates dates".split()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def typed(rows):
    return [
        {
            k: (
                None
                if v == ""
                else v
                if k in TEXT
                else int(v)
                if k in INTEGER
                else D(v)
            )
            for k, v in r.items()
        }
        for r in rows
    ]


def paths(panel):
    if panel not in BOOKS:
        raise ValueError("STOP panel")
    return {b: typed(read(HERE / "shared" / f"{panel}-{b}.csv")) for b in BOOKS[panel]}


def horizons():
    return typed(read(HQ / "r133/results/sol_2/output/horizons.csv"))


def controls():
    return typed(read(HQ / "r180/acceptance/output/s01.csv"))
