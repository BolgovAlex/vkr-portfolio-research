"""Сопоставление прогнозного выбора месяца с постоянной и прошлой долями"""

import json
from math import fsum
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "results" / "sol_2"))
from r159 import feed
from r159.feed import require
from r159.results.astra.run import _measure
from r159.results.sol_1.api import timing
from r159.results.sol_2.run import summarize
from r159.results.sol_3.api import settlement
from r159.results.sol_4.api import _analyse

CONTROLS = ("fixed", "past")
FIELDS = ("mean", "low", "high")


def verdict(pair):
    bounds = [pair[k] for k in CONTROLS]
    if any(v is None for v in bounds):
        return "UNKNOWN"
    if all(v["mean"] >= feed.DELTA and v["low"] > 0 for v in bounds):
        return "JOINT"
    if all(v["mean"] <= -feed.DELTA and v["high"] < 0 for v in bounds):
        return "CONTROLS"
    if all(-feed.DELTA < v["low"] <= v["high"] < feed.DELTA for v in bounds):
        return "CLOSE"
    return "INCONCLUSIVE"


def verify_counts(t, g, cash, stress, n):
    signs = g["signs"]
    for k in ("more", "less"):
        require(sum(signs[k].values()) == t[k]["fixed"], "Состав групп")
    require(
        sum(sum(v.values()) for v in signs.values()) == n
        and signs["same"]["equal"] == n - t["active"],
        "Неизменные пакеты",
    )
    require(t["violations"]["joint"] == 0, "Прогнозная граница")
    before = cash["before"]
    require(
        before["joint"] - before["fixed"] == cash["only_joint"] - cash["only_fixed"],
        "Разность нехваток",
    )
    for key in feed.RULES:
        require(
            cash["empty"] <= before[key] <= n
            and 0 <= cash["half_sales"][key] <= before[key],
            "Условия оплаты",
        )
        require(0 <= stress["1"][key] <= stress["10"][key] <= n, "Порядок цен")
    require(
        stress["loss_min"] <= 0 <= stress["loss_max"]
        and stress["count_min"] <= stress["count_max"],
        "Стресс исполнения",
    )


def match(name, result):
    path = HERE.parent / "results" / name / "output" / "summary.json"
    require(
        json.loads(path.read_text())["result"] == result,
        "Различие с опубликованной сводкой " + name,
    )


def main(data):
    rows = feed.panel(data, with_close=True)
    signals = tuple(
        {k: v for k, v in r.items() if k not in ("net", "a", "b")} for r in rows
    )
    t = timing(signals)
    cash = settlement(signals)
    stress, safe = _analyse(signals)
    require(safe, "Недостаточная опора границ проскальзывания")
    g = summarize(rows)["result"]
    ceiling, possible = _measure(rows)
    require(
        ceiling["certified"] and ceiling["lower"] is not None,
        "Недостаточная опора границы",
    )
    verify_counts(t, g, cash, stress, len(rows))
    results = {}
    for b in map(str, feed.BLOCKS):
        effect = t["past_effect"][b]
        require(
            effect["n"] == len(rows) and min(effect["support"]) >= 5, "Опора оборота"
        )
        t["past_effect"][b] = {k: effect[k] for k in FIELDS}
        pair = {k: g[k][b] for k in CONTROLS}
        for c, v in pair.items():
            direct = [r["net"]["joint"] - r["net"][c] for r in rows]
            require(
                v is not None and abs(v["mean"] - fsum(direct) / len(rows)) <= feed.EPS,
                "Средняя разность",
            )
        require(
            pair["fixed"]["mean"] <= ceiling["upper"] + feed.EPS,
            "Превышение границы при одинаковом обороте",
        )
        results[b] = dict(
            growth_bp={c: [v[k] * 10000 for k in FIELDS] for c, v in pair.items()},
            turnover_past_pp=[effect[k] * 100 for k in FIELDS],
            verdict=verdict(pair),
        )
    for role, summary in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (ceiling, t, g, cash, stress),
        strict=True,
    ):
        match(role, summary)
    report = dict(
        n=len(rows),
        variable=t["active"],
        threshold_bp=10000 * feed.DELTA,
        tests=results,
        primary=results["6"]["verdict"],
        budget_fixed="MATCH",
        forecast_violations=t["violations"],
        signs=g["signs"],
        known_future_bp=[10000 * ceiling[k] for k in ("lower", "upper")],
        threshold_possible_with_future=possible,
        cash=cash,
        stress=stress,
        independent_market="UNKNOWN",
    )
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
