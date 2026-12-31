"""Дополнительные вложения, рост и доступность выручки на одном входе"""

from collections import Counter
import csv
from fractions import Fraction as Q
import json
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r147 import feed
from r147.results.astra.api import certificate
from r147.results.sol_1.api import compare
from r147.results.sol_2.api import evaluate
from r147.results.sol_3.api import funding
from r147.results.sol_4.api import reprice

require = feed.require
OUT = HERE.parent / "results"
F = Q(1, 1000)
EPS = Q(1, 10**10)


def signal(row):
    return {k: v for k, v in row.items() if k != "r"}


def geometry(s):
    proof = certificate(s)
    size = compare(s)
    require(proof["status"] == size["status"] == s["status"] != "STOP", "Общая база")
    n = sum(v > 0 for v in s["a"])
    clip, ray = s["clip"], s["ray"]
    require(
        proof["n"] == n
        and proof["bound"] == feed.KEEP * (1 - F) - 2 * F * max(n - 1, 0) >= 0,
        "Граница применимости",
    )
    require(clip["q"] == tuple(min(v, clip["high"]) for v in s["a"]), "Потолок")
    require(min(*clip["margins"], *ray["margins"]) >= 0, "Два срока и лимиты")
    require(
        (proof["due_slack"], proof["remaining_slack"]) == clip["margins"][:2],
        "Сертификат",
    )
    require(
        size["left"] == sum(s["a"]) - clip["stock"] >= 0
        and size["extra"] == clip["stock"] - ray["stock"] >= 0,
        "Вложения",
    )
    if size["left"] > 0:
        require(min(clip["margins"][:2]) == 0, "Касание защиты")
    return size["extra"]


def money(s):
    ordered = {}
    for pct in (0, 50, 100):
        r = funding(s, pct)
        require(r["status"] == s["status"], "Статус денег")
        for arm in ("clip", "ray"):
            amount = r[arm + "_stock"]
            margin = r[arm + "_margin"]
            p = s[arm]
            free = 1 - sum(s["c"], s["e"])
            available = free + Q(pct, 100) * (1 - F) * p["sells"] - (1 + F) * p["buys"]
            require(
                ordered.get(arm, 0) <= amount <= p["stock"] and margin >= 0,
                "Порядок вложений",
            )
            require(
                (amount < p["stock"]) == (available < 0)
                and margin == max(0, available),
                "Поступления",
            )
            ordered[arm] = amount
        yield r["clip_stock"] - r["ray_stock"]


def growth(row):
    r = evaluate(row)
    clip, ray = row["clip"], row["ray"]
    a, b = feed.growth(clip, row), feed.growth(ray, row)
    require(
        r["status"] == row["status"] and abs(log(a) - log(b) - r["log_gap"]) < 1e-12,
        "Рост",
    )
    require(abs(r["costs"] - float(ray["cost"] - clip["cost"])) < 1e-12, "Затраты")
    require(
        abs(r["exposure"] + r["composition"] + r["costs"] - (a - b)) < 1e-12,
        "Разложение",
    )
    return r["log_gap"]


def references(book, volume, changes):
    with (OUT / "sol_1/output/comparison.csv").open(newline="") as src:
        sizes = next(v for v in csv.DictReader(src) if v["book"] == book)
    with (OUT / "sol_2/output/growth.csv").open(newline="") as src:
        returns = next(
            v for v in csv.DictReader(src) if v["book"] == book and v["scope"] == "ALL"
        )
    require(
        sizes["publication_stock"] == returns["status"] == "OK"
        and len(volume) == 205
        and len(changes) == 270,
        "Охват",
    )
    require(
        all(sum(abs(x) > EPS for x in values) >= 5 for values in (volume, changes)),
        "Опора",
    )
    delta = round(100 * fsum(volume) / len(volume), 8)
    gap = round(10000 * fsum(changes) / len(changes), 6)
    require(
        delta == float(sizes["extra_pp"]) and gap == float(returns["log_gap_bp"]),
        "Опубликованные средние",
    )
    return dict(active_extra_pp=delta, log_gap_bp=gap)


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
        for i, row in enumerate(chosen):
            s = signal(row)
            require(
                s["end"] == feed.DAYS[i + 1] and len(s["history"]) == min(i + 1, 12),
                "Календарь",
            )
            gain = geometry(s)
            zero, half, full = money(s)
            require(full == gain, "Доступность выручки")
            stress = reprice(s)
            require(
                stress["status"] != "STOP" and stress["extra"] >= 0, "Ухудшение цены"
            )
            if s["ready"]:
                volume.append(gain)
                counts["strict"] += gain > 0
                counts["material"] += gain > EPS
                counts["retain_100bp"] += gain > EPS and stress["extra"] > EPS
                counts["reversal_zero"] += gain > EPS and zero < -EPS
                counts["reversal_half"] += gain > EPS and half < -EPS
            else:
                require(s["clip"]["stock"] == s["ray"]["stock"] == 0, "Денежный месяц")
            changes.append(growth(row))
        results[book] = dict(
            active=len(volume), **counts, **references(book, volume, changes)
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
        json.dumps(joint(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True)
    )
