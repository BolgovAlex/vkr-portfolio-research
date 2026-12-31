"""Сколько вложений и роста дают решения с одновременным учетом кассы"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r148 import feed
from r148.results.astra.api import certificate
from r148.results.sol_1.api import compare
from r148.results.sol_2.api import evaluate
from r148.results.sol_3.api import threshold
from r148.results.sol_4.api import reprice

OUT = HERE.parent / "results"
F = Q(1, 1000)
EPS = Q(1, 10**10)
require = feed.require


def signal(row):
    return {k: v for k, v in row.items() if k != "r"}


def choice(s, pct):
    entry = s["plans"][pct]
    cert = certificate(s, pct)
    cmp = compare(s, pct)
    require(entry and cert["status"] == cmp["status"] == "OK", "Общая база")
    arm = max(("ray", "clip"), key=lambda k: (entry[k]["stock"], -entry[k]["cost"]))
    require(arm == cmp["winner"] == entry["winner"], "Выбор контроля")
    best = entry["best"]
    control = entry[arm]
    require(
        min(*best["margins"], best["free"], *control["margins"], control["free"]) >= 0,
        "Деньги и риски",
    )
    require(
        all(0 <= q <= a for q, a in zip(best["q"], s["a"], strict=True)),
        "Пределы заявок",
    )
    require(
        best["stock"] == cert["spendable"] <= cert["capacity"]
        and best["stock"] - best["buys"] == cert["retained"],
        "Номинал",
    )
    require(
        best["stock"] - control["stock"] == cmp["extra"] >= 0 and cmp["missing"] >= 0,
        "Граница",
    )
    return best, control, cmp["extra"]


def funding(s):
    rule = threshold(s)
    require(rule["status"] == "OK" and 0 <= rule["share"] <= 1, "Доля поступлений")
    full = s["plans"][100]["best"]
    free = 1 - sum(s["c"], s["e"])
    require(
        rule["needed"]
        == max(0, (1 + F) * full["buys"] - free)
        == (1 - F) * full["sells"] * rule["share"],
        "Поступления",
    )
    for pct in feed.LEVELS:
        best = s["plans"][pct]["best"]
        require(
            (best["stock"] == full["stock"]) == (rule["share"] <= Q(pct, 100)),
            "Возврат к максимуму",
        )
    return rule["share"]


def price(s):
    p = reprice(s)
    require(p["status"] == "OK", "Пересчет")
    fixed = feed.point(s, s["plans"][0]["best"]["q"], 0, 100)
    require(
        p["fixed_free"] == fixed["free"] and p["fixed_min"] == min(fixed["margins"]),
        "Цена продажи и покупки",
    )
    return min(p["fixed_free"], p["fixed_min"]) < 0


def change(row, best, control):
    effect = evaluate(row, 0)
    a = feed.growth(best, row)
    b = feed.growth(control, row)
    require(
        effect["status"] == "OK" and abs(log(a) - log(b) - effect["log_gap"]) < 1e-12,
        "Изменение роста",
    )
    require(
        abs(sum(effect[k] for k in ("costs", "composition", "exposure")) - a + b)
        < 1e-12,
        "Сумма эффектов",
    )
    return effect["log_gap"], max(0, 1 - a) - max(0, 1 - b)


def check_mean(values, multiplier, precision, record):
    require(sum(abs(x) > EPS for x in values) >= 5, "Недостаточная опора")
    value = round(multiplier * fsum(values) / len(values), precision)
    require(value == float(record), "Открытое среднее")
    return value


def public(book, volume, changes, losses):
    with (OUT / "sol_1/output/comparison.csv").open(newline="") as src:
        sizes = next(
            v for v in csv.DictReader(src) if v["book"] == book and v["pct"] == "0"
        )
    with (OUT / "sol_2/output/comparison.csv").open(newline="") as src:
        rows = list(csv.DictReader(src))
        withheld = ("simple_gap_bp", "exposure_bp", "composition_bp", "costs_bp")
        require(
            all(r.get(k, "") in ("", "UNKNOWN") for r in rows for k in withheld),
            "Ограничение публикации",
        )
        returns = next(
            v
            for v in rows
            if v["book"] == book and v["scope"] == "ALL" and v["pct"] == "0"
        )
    require(
        len(volume) == 205 and len(changes) == 270 and int(returns["paired"]) == 270,
        "Календарь",
    )
    return dict(
        active_extra_pp=check_mean(volume, 100, 8, sizes["extra_pp"]),
        log_gap_bp=check_mean(changes, 10000, 6, returns["log_gap_bp"]),
        downside_bp=check_mean(losses, 10000, 6, returns["downside_gap_bp"]),
    )


def joint(rows):
    scope = feed.scope(rows)
    require(
        len(rows) == 810
        and feed.DAYS[0] == "1996-12-31"
        and feed.DAYS[-1] == "2019-06-28",
        "Граница данных",
    )
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4"):
        report = json.loads((OUT / role / "output/summary.json").read_text())
        require(report["scope"] == scope, role)
    results = {}
    for book in feed.BOOKS:
        chosen = [row for row in rows if row["book"] == book]
        require(tuple(row["day"] for row in chosen) == feed.DAYS[:-1], "Даты")
        counts = Counter()
        volume = []
        changes = []
        losses = []
        for i, row in enumerate(chosen):
            s = signal(row)
            require(
                s["end"] == feed.DAYS[i + 1] and len(s["history"]) == min(i + 1, 12),
                "Граница сигнала",
            )
            best, control, extra = choice(s, 0)
            share = funding(s)
            counts["fail_100bp"] += price(s)
            if s["ready"]:
                zero = s["plans"][0]
                full = s["plans"][100]
                reversal = (
                    full["clip"]["stock"] - full["ray"]["stock"] > EPS
                    and zero["ray"]["stock"] - zero["clip"]["stock"] > EPS
                )
                counts["full_zero"] += share == 0
                counts["full_half"] += share <= Q(1, 2)
                counts["gain"] += extra > EPS
                counts["prior_reversal"] += reversal
                counts["gain_reversal"] += reversal and extra > EPS
                counts["gain_no_extra_buy"] += (
                    extra > EPS and best["buys"] - control["buys"] <= EPS
                )
                volume.append(extra)
            else:
                require(best["stock"] == control["stock"] == 0 and share == 0, "Деньги")
            gap, loss = change(row, best, control)
            changes.append(gap)
            losses.append(loss)
        results[book] = dict(
            active=len(volume), **counts, **public(book, volume, changes, losses)
        )
    return dict(
        scope=scope,
        books=results,
        actual_execution="UNKNOWN",
        annual_var="UNKNOWN",
        path="NOT_RUN",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            joint(tuple(feed.walk(Path(sys.argv[1]), outcomes=True))),
            indent=2,
            sort_keys=True,
        )
    )
