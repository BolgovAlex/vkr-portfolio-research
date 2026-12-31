"""Отличаем качество прогноза от изменения структуры и возможности сделки"""

import json
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r144 import feed
from r144.results.astra.api import forecast
from r144.results.sol_1.api import estimate
from r144.results.sol_2.api import attribution
from r144.results.sol_3.api import liquidity
from r144.results.sol_4.api import reprice, _costs as signal_costs

require = feed.require


def verdict(x):
    delta = feed.DELTA
    if x["mean"] >= delta and x["low"] > 0:
        return "ADVANTAGE"
    if x["mean"] <= -delta and x["high"] < 0:
        return "CONTROL"
    if x["low"] > -delta and x["high"] < delta:
        return "EQUIVALENT"
    return "UNKNOWN"


def report(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )


def feasible(row):
    fractions = []
    for arm in ("H", "B"):
        money = liquidity(row, arm, True)
        p = reprice(row, arm, 0)
        require(abs(p["factor"] - row["g"][arm]) <= feed.EPS, "Цена без смещения")
        free = money["initial"] + money["proceeds"] - money["required"]
        require(
            abs(free - p["A"] + fsum(row["points"][arm]["x"])) <= feed.EPS,
            "Расходы на обеих сторонах",
        )
        require(money["fraction"] is not None, "Недостаток после поступлений")
        fractions.append(money["fraction"])
    return max(fractions)


def stressed_choice(row):
    signal = {k: row[k] for k in ("points", "c", "e")}
    change = {
        a: log(signal_costs(signal, a, 100)["A"] / row["points"][a]["A"])
        for a in ("H", "B")
    }
    return feed.choose(row["pred"]["mix"] + change["B"] - change["H"])


def combine(rows):
    changes = [r["choice"]["mix"] != r["choice"]["H"] for r in rows]
    scope = dict(
        months=len(rows),
        ready=sum(r["ready"] for r in rows),
        mix_B=sum(r["choice"]["mix"] == "B" for r in rows),
        H_B=sum(r["choice"]["H"] == "B" for r in rows),
        switches=sum(changes),
    )
    require(
        (scope["months"], scope["ready"], rows[0]["day"], rows[-1]["end"])
        == (270, 205, "1996-12-31", "2019-06-28"),
        "Календарь",
    )
    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4"):
        require(scope == report(role)["scope"], "Единые решения " + role)
    quality = forecast(rows)
    require(quality["mse_H"] > 0, "Базовая ошибка")
    # Сверяем только уже разрешенные к публикации ошибки
    for name in ("mse_mix", "mse_H"):
        check = next(s for s in report("astra")["estimates"] if s["measure"] == name)
        require(
            check["status"] == "OK" and abs(check["mean"] - 1e8 * quality[name]) < 1e-6,
            "Единицы MSE",
        )
    categories = {}
    for control in ("by_H", "H", "B", "M"):
        estimate0 = estimate(rows, control)
        parts = attribution(rows, control)
        require(abs(estimate0["mean"] - parts["total"]) <= feed.EPS, "Состав и расходы")
        if control == "by_H":
            require(
                abs(estimate0["plus"] + estimate0["minus"] - parts["total"])
                <= feed.EPS,
                "Оба направления переключения",
            )
        categories[control] = verdict(estimate0)
    joint = all(categories[k] == "ADVANTAGE" for k in ("by_H", "H", "B"))
    require(
        joint == report("sol_1")["joint"]["6"]["three_controls"],
        "Критерий трех сравнений",
    )
    need = [feasible(r) for r in rows]
    cash = {}
    for level in (0, 50, 100):
        allowed = [x <= level / 100 for x in need]
        cash[str(level)] = dict(
            both=sum(allowed),
            switches=sum(
                ok and changed for ok, changed in zip(allowed, changes, strict=True)
            ),
        )
    shifted = sum(stressed_choice(r) != r["choice"]["mix"] for r in rows)
    # Средние переключений и интервалы малых групп остаются внутри расчета
    return dict(
        scope=scope,
        mse_reduction_percent=round(
            100 * (1 - quality["mse_mix"] / quality["mse_H"]), 3
        ),
        better_mse=quality["high"] < 0,
        decisions=categories,
        three_controls=joint,
        forecast_and_choice=bool(quality["high"] < 0 and joint),
        cash_percent=cash,
        changed_at_100_bp=shifted,
        submission="STOP",
        independent_result="UNKNOWN",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            combine(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True
        )
    )
