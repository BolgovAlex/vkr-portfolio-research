"""Опубликованные массы R133 и агрегаты R132 при исходной цене покупки"""

import csv
from dataclasses import dataclass
from decimal import Decimal as D
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    "r133/results/sol_4/output/summary.json",
    "r133/results/sol_4/output/dates.csv",
    "r132/results/sol_4/output/metrics.csv",
)
BOOKS = "HBME"
SCOPES = ("ALL", "STRICT", "FLAT")
LEVELS = (90, 95, 99)
PP = D("0.000001")
CENT = D("0.01")
FEE = D("0.0003")
PARTS = {
    "C": "nominal_transferred",
    "U": "nominal_unverified",
    "P": "missing_price",
    "Z": "below_one_share",
    "R": "positive_rounding",
}
COUNTS = (
    "targets",
    "missing",
    "zero",
    "positive",
    "transferred",
    "transfer_unknown",
    "censored",
)
PERCENTAGES = (
    "missing_of_all_target_budget",
    "zero_of_all_target_budget",
    "rounding_of_all_target_budget",
    "nominal_of_all_target_budget",
    "commission_of_all_target_budget",
    "cash_of_nav",
    "reserve_of_nav",
)
MEANS = (
    "nav",
    "assigned",
    "missing",
    "zero_budget",
    "rounding",
    "nominal",
    "commission",
    "reserve",
)


def require(ok, label):
    if not ok:
        raise ValueError(label)


@dataclass(frozen=True)
class Scope:
    name: str
    n: int
    counts: dict
    pct: dict
    mean: dict


@dataclass(frozen=True)
class Book:
    key: str
    parts: dict
    scopes: dict


def _scope(name, metric, dates):
    rows = [r for r in dates if name == "ALL" or r["prior"] == name]
    n = len(rows)
    require(
        n == {"ALL": 137, "STRICT": 108, "FLAT": 29}[name]
        and n == int(metric["attempted"]) == int(metric["ok"]) == int(metric["active"]),
        "Размер группы",
    )
    counts = {k: sum(int(r[k]) for r in rows) for k in COUNTS}
    require(
        all(
            counts[k] == int(metric[k])
            for k in ("targets", "missing", "zero", "positive")
        ),
        "Цели двух выпусков",
    )
    require(
        counts["targets"] == counts["missing"] + counts["positive"] + counts["zero"]
        and counts["positive"]
        == counts["transferred"] + counts["censored"] + counts["transfer_unknown"],
        "Состав назначений",
    )
    pct = {k: D(metric["pct_" + k]) for k in PERCENTAGES}
    usd = {k: D(metric["mean_" + k + "_usd"]) for k in MEANS}
    require(
        all(x.is_finite() and 0 <= x <= 100 for x in pct.values())
        and all(x.is_finite() and x >= 0 for x in usd.values())
        and usd["assigned"] > 0
        and usd["nav"] > 0,
        "Доли и средние",
    )
    return Scope(name, n, counts, pct, usd)


def check(b):
    whole = b.scopes["ALL"]
    a = b.parts
    require(
        all(x.is_finite() and 0 <= x <= 100 for x in a.values())
        and abs(sum(a.values()) - 100) <= 5 * PP,
        "Баланс пяти частей",
    )
    for field, items in (
        ("missing", "P"),
        ("zero", "Z"),
        ("rounding", "ZR"),
        ("nominal", "CU"),
    ):
        v = whole.pct[field + "_of_all_target_budget"]
        require(
            abs(sum(a[i] for i in items) - v) <= (len(items) + 1) * PP,
            "Различие R132 и R133",
        )
    for k in COUNTS:
        require(
            whole.counts[k] == sum(b.scopes[name].counts[k] for name in SCOPES[1:]),
            "Охват фаз",
        )
    require(whole.counts["zero"] > 0 or a["Z"] == 0, "Нулевой счетчик")


def cases():
    report = json.loads((ROOT / INPUTS[0]).read_text(encoding="utf-8"), parse_float=D)
    with (ROOT / INPUTS[1]).open(encoding="utf-8", newline="") as f:
        dates = list(csv.DictReader(f))
    with (ROOT / INPUTS[2]).open(encoding="utf-8", newline="") as f:
        metrics = [r for r in csv.DictReader(f) if r["bp"] == "0"]
    keys = {(r["book"], r["prior"]): r for r in metrics}
    require(
        len(keys) == len(metrics) == 12
        and set(keys) == {(k, v) for k in BOOKS for v in SCOPES},
        "Ключи сводки",
    )
    days = sorted({r["day"] for r in dates})
    require(
        len(days) == 137
        and (days[0], days[-1]) == ("2010-07-30", "2021-11-30")
        and [(r["day"], r["book"]) for r in dates]
        == [(d, b) for d in days for b in BOOKS],
        "Календарь R133",
    )
    out = []
    for key in BOOKS:
        ref = report["by_book"][key]
        raw = ref["money"]
        require(raw["merged_categories"] == [], "Нераздельные статьи")
        parts = {k: D(raw["target_budget_pct"][name]) for k, name in PARTS.items()}
        group = [r for r in dates if r["book"] == key]
        scopes = {v: _scope(v, keys[key, v], group) for v in SCOPES}
        b = Book(key, parts, scopes)
        require(
            all(scopes["ALL"].counts[k] == ref["counts"][k] for k in COUNTS),
            "Счетчики R133",
        )
        check(b)
        out.append(b)
    return out


def book(key):
    require(key in tuple(BOOKS), "Книга")
    return next(b for b in cases() if b.key == key)
