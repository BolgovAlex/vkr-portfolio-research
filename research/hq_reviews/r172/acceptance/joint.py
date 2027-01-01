"""Сравнение готовых составов с равной суммой покупки в каждой паре"""

from pathlib import Path
import json
import sys
import math

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r172 import feed
from r172.feed import require
from r172.results.astra.api import mixture
from r172.results.sol_1.api import paired
from r172.results.sol_2.api import attribution
from r172.results.sol_3.api import risk
from r172.results.sol_4.api import prices

ROLES = {
    "astra": mixture,
    "sol_1": paired,
    "sol_2": attribution,
    "sol_3": risk,
    "sol_4": prices,
}


def saved(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )["result"]


def decision(mean, low, high):
    if mean >= feed.DELTA and low > 0:
        return "FIRST"
    if mean <= -feed.DELTA and high < 0:
        return "SECOND"
    if -feed.DELTA < low <= high < feed.DELTA:
        return "EQUIVALENT"
    return "UNCERTAIN"


def audit(parts, key):
    a, d, c, tail, exe = [parts[r][key] for r in ROLES]
    keys = ("months", "active", "invested", "wins", "losses")
    require(
        all(
            all(part[key][name] == a[name] for name in keys) for part in parts.values()
        ),
        "Знаменатели",
    )
    require(
        a["months"] == 270 and a["active"] == 205 and c["balance_ok"] == 270,
        "Календарь и касса",
    )
    main = d["blocks"]["6"]
    if main is None or c["total"] is None:
        # При конфликте закрываем всю сборку до исправления связанной публикации
        require(
            all(x is None for x in d["blocks"].values())
            and d["active_mean"] is None
            and all(
                c[x] is None for x in ("total", "left_only", "right_only", "common")
            )
            and all(a[x] is None for x in ("half_first", "half_second", "jensen")),
            "Локальное подавление не согласовано",
        )
    else:
        require(abs(main["mean"] - c["total"]) <= 1.1e-6, "Вклад состава")
    if (
        main is not None
        and a["half_first"] is not None
        and a["half_second"] is not None
    ):
        require(
            abs(main["mean"] - a["half_second"] + a["half_first"]) <= 1.6e-6,
            "Разность концов",
        )
    require(tail["risk_gt"] + tail["risk_lt"] + tail["risk_eq"] == 205, "Риск")
    for item in exe["slip"].values():
        require(
            item["strict_shared"]
            == item["strict_independent"] + item["restored"]
            <= a["wins"] + a["losses"],
            "Границы цены",
        )
    return dict(
        **{k: a[k] for k in keys},
        blocks=d["blocks"],
        verdict=d["verdict"],
        common=c["common"],
        interior=a["interior"],
        mse_gain=a["mse_gain"],
        es_diff=tail["es_diff"],
        es_binding=tail["binding"]["es"],
        slip100=exe["slip"]["100"],
    )


def report(parts):
    return {k: audit(parts, k) for k in feed.PAIRS}


def calculate(root):
    rows = feed.panel(root)
    result = report({r: fn(rows) for r, fn in ROLES.items()})
    values = []
    for row in rows:
        p = row["pairs"]["BH"]
        for pos, g in zip(p["v"], p["g"], strict=True):
            require(
                sum(pos, feed.ZERO) == p["amount"]
                and p["cash"] >= 0
                and p["fee"] == p["amount"] / 1000,
                "Сумма покупки",
            )
            end = p["cash"] + sum(
                (x * (1 + y) for x, y in zip(pos, row["actual"], strict=True) if x),
                feed.ZERO,
            )
            require(g == end and g > 0, "Закрытие")
        require(row["ready"] or (p["amount"] == 0 and p["g"] == (1, 1)), "Нет сигнала")
        values.append(math.log(float(p["g"][0])) - math.log(float(p["g"][1])))
    main = result["BH"]["blocks"]["6"]
    if main is not None:
        s = feed.interval(values, 6)
        require(min(s["support"]) >= 5, "Опора")
        require(
            all(abs(s[k] * 10000 - main[k]) < 1.1e-6 for k in ("mean", "low", "high")),
            "Интервал",
        )
        require(
            result["BH"]["verdict"] == decision(s["mean"], s["low"], s["high"]),
            "Критерий",
        )
    return result


def cli():
    try:
        print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
    except Exception as exc:
        if str(exc).startswith("UNKNOWN"):
            raise SystemExit("UNKNOWN - нет обязательного исхода") from None
        raise SystemExit("STOP - совместный расчет не подтвержден") from None


if __name__ == "__main__":
    cli()
