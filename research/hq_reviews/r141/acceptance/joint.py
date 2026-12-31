"""Сопоставление реализованных годовых потерь на одних и разных окнах"""

from math import fsum, isclose, log1p
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from r141 import feed
from r141.results.astra.api import compare
from r141.results.sol_1.api import limits
from r141.results.sol_2.api import risk
from r141.results.sol_3.api import costs
from r141.results.sol_4.api import clusters


def require(test, reason):
    if not test:
        raise ValueError(reason)


def supported(values):
    require(sum(v != 0 for v in values) >= 5, "Недостаточная поддержка")


def bounds(x, y):
    r = compare(x, y)
    require(
        r["paired"] <= r["own"] + 1e-12 and r["own"] <= r["reverse"] + 1e-12,
        "Порядок крайних средних",
    )
    require(
        isclose(r["own"], risk(x)["es"] - risk(y)["es"], abs_tol=1e-12), "Свой хвост"
    )
    return r


def pairs(b, c):
    x, y = b["loss"], c["loss"]
    n = len(x)
    r = bounds(x, y)
    _, wx = feed.tail(x)
    _, wy = feed.tail(y)
    supported([i * u - j * v for i, j, u, v in zip(x, y, wx, wy, strict=True)])
    result = dict(
        own_pp=round(100 * r["own"], 6),
        shared_windows=sum(u * v > 0 for u, v in zip(wx, wy, strict=True)),
    )
    if wx != wy:
        supported([v * (i - j) for i, j, v in zip(x, y, wy, strict=True)])
        supported([i * (u - v) for i, u, v in zip(x, wx, wy, strict=True)])
        result.update(
            paired_pp=round(100 * r["paired"], 6),
            selection_pp=round(100 * (r["own"] - r["paired"]), 6),
        )
    else:
        require(isclose(r["paired"], r["own"], abs_tol=1e-12), "Одинаковые веса")
    phases = [bounds(x[i::12], y[i::12])["own"] for i in range(12)]
    result["phase_counts"] = dict(
        lower=sum(a < 0 for a in phases),
        equal=phases.count(0),
        higher=sum(a > 0 for a in phases),
    )
    signed = [log1p(-i) - log1p(-j) for i, j in zip(x, y, strict=True)]
    effect = costs(b, c, (1 / n,) * n)
    require(
        isclose(effect["net"], fsum(signed) / n, abs_tol=1e-12)
        and isclose(effect["net"], effect["gross"] - effect["drag"], abs_tol=1e-12),
        "Вклад комиссии",
    )
    require(
        sum(i != j for i, j in zip(b["fee"], c["fee"], strict=True)) >= 5, "Расходы"
    )
    supported(signed)
    result["log_bp"] = {k: round(value * 10000, 2) for k, value in effect.items()}
    return result


def joint(data):
    p = feed.panel(data)
    books = p["books"]
    paths = {k: limits(b) for k, b in books.items()}
    report = {}
    for k, b in books.items():
        x = b["loss"]
        r, cl, d = risk(x), clusters(x), paths[k]
        require(
            r["n"] == 259
            and r["above"] == cl["above"] == d["both"]
            and d["loss_only"] == 0,
            "Потеря и просадка",
        )
        require(cl["groups"] <= cl["disjoint"] <= r["above"], "Пересечение")
        require((r["var"] <= feed.LIMIT) == (20 * r["above"] <= r["n"]), "Порог")
        _, w = feed.tail(x)
        supported([i * u for i, u in zip(x, w, strict=True)])
        report[k] = dict(
            es_percent=round(100 * r["es"], 6),
            above=r["above"],
            disjoint=cl["disjoint"],
            mdd_percent=round(100 * d["mdd"], 2),
            drawdown_only=d["drawdown_only"],
        )
        if k in ("H", "B"):
            report[k]["mdd_test"] = d["mdd"] - paths["M"]["mdd"] <= 0.05
            report[k]["turnover_test"] = d["turnover"] - paths["M"]["turnover"] <= 0.25
    return dict(
        scope=p["scope"],
        books=report,
        pairs={a + "-" + b: pairs(books[a], books[b]) for a, b in feed.PAIRS},
        future_risk="UNKNOWN",
    )


if __name__ == "__main__":
    print(json.dumps(joint(Path(sys.argv[1])), sort_keys=True, indent=2))
