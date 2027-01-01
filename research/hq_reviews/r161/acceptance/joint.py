"""Допуски прогнозов и последующий рост на одном календаре"""

from pathlib import Path
from math import fsum
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "results" / "sol_2"))
from r161 import feed
from r161.feed import require
from r161.results.astra.api import agreement
from r161.results.sol_1.api import curvature
from r161.results.sol_2.run import summarize
from r161.results.sol_3.api import settlement
from r161.results.sol_4.api import friction

CONTROLS = ("U", "XH")


def grade(value):
    if value is None:
        return "UNKNOWN"
    lo, mean, hi = (value[k] for k in ("low", "mean", "high"))
    d = feed.DELTA
    require(lo <= hi, "Интервал")
    if mean >= d and lo > 0:
        return "ADVANTAGE"
    if mean <= -d and hi < 0:
        return "CONTROL_ADVANTAGE"
    if -d < lo and hi < d:
        return "CLOSE"
    return "INCONCLUSIVE"


def both(labels):
    if "UNKNOWN" in labels:
        return "UNKNOWN"
    return labels[0] if labels[0] == labels[1] else "INCONCLUSIVE"


def timeline(rows):
    for r in rows:
        require(
            r["budget"] * (1 + r["a"])
            <= r["cash"] + r["rho_pct"] * 0.01 * (1 - r["b"]) * r["sales"] + feed.EPS,
            "Деньги",
        )
        require(
            0 <= r["bound"][1] - r["bound"][0] <= feed.WIDTH
            and r["bound"][1] == r["regrets"]["C"][1],
            "Ширина",
        )
        require(
            abs(r["A"] + r["a"] * r["budget"] + r["b"] * r["sales"] - 1) <= feed.EPS,
            "Издержки",
        )
    return rows


def compare(role, result):
    path = HERE.parent / "results" / role / "output" / "summary.json"
    require(json.loads(path.read_text())["result"] == result, role)


def main(data):
    all_rows = timeline(feed.panel(data, with_close=True))
    base = tuple(
        {k: v for k, v in row.items() if k not in ("actual", "net")} for row in all_rows
    )
    a = agreement(base)
    line = curvature(base)
    growth = summarize(all_rows)["result"]
    cash = settlement(
        {
            pct: timeline(feed.panel(data, rho_pct=pct)) if pct else base
            for pct in feed.old.CASH
        }
    )
    price = friction(
        {
            bp: timeline(feed.panel(data, slip_bp=bp)) if bp else base
            for bp in feed.old.SLIPS
        }
    )
    for role, report in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (a, line, growth, cash, price),
        strict=True,
    ):
        compare(role, report)
    for k in ("choice", "choice_status", "all_status"):
        require(a[k] == cash["0"][k] == price["0"][k], "База")
    for m in ("H", "B"):
        require(line[m]["exact_status"] == a["candidates"]["X" + m], "Кандидат")
    require(cash["100"]["choice"] == price["0"]["frozen_any"] == 0, "Полная оплата")
    other = sum(
        r["choice"]
        and r["status"] == "YES"
        and all(feed.classify(r["regrets"][k]) == "NO" for k in ("U", "XH", "XB"))
        for r in base
    )
    require(other <= a["neither"] <= a["choice_status"]["YES"], "Разбиение")
    tests = {}
    for b in ("6", "3", "12"):
        labels = []
        result = {}
        for k in CONTROLS:
            v = growth[k]["intervals"][b]
            require(sum(growth[k]["signs"].values()) == len(all_rows), "Пары")
            mean = fsum(r["net"]["C"] - r["net"][k] for r in all_rows) / len(all_rows)
            require(v is None or abs(mean - v["mean"]) <= feed.EPS, "Оценка")
            labels.append(grade(v))
            result[k] = dict(
                verdict=labels[-1],
                bp=[10000 * v[field] for field in ("mean", "low", "high")]
                if v is not None
                else None,
            )
        tests[b] = dict(overall=both(labels), **result)
    report = dict(
        n=len(base),
        agreement=a,
        other_needed=other,
        curvature=line,
        growth=tests,
        threshold_bp=10000 * feed.DELTA,
        signs={k: growth[k]["signs"] for k in CONTROLS},
        cash=cash,
        price=price,
        primary=tests["6"]["overall"],
        independent_market="UNKNOWN",
    )
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
