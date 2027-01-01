"""Экономия оборота и допуск по росту на общем календаре"""

from itertools import combinations
from math import isclose
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r158 import feed
from r158.feed import require
from r158.results.astra.api import frontier
from r158.results.sol_1.api import turnover
from r158.results.sol_2.api import growth
from r158.results.sol_3.api import liquidity
from r158.results.sol_4.api import stress

PRIMARY = ("robust", "half", "full")
BLOCKS = ("6", "3", "12")


def joint_gate(turn, net):
    return turn["high"] < 0 and net["low"] > -feed.DELTA


def report(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )["result"]


def check_rows(a, t, m, f, n):
    require(
        all(a[k] == t[k] for k in ("optional", "floor", "boosted")),
        "Реакция на прогноз",
    )
    require(
        0 <= a["floor"] <= a["optional"] <= n
        and not a["failures"]
        and not t["limits_failed"],
        "Допуск",
    )
    require(
        m["floor_short"] <= m["no_solution"] == m["before"]["joint"] <= n,
        "Пересечение и деньги",
    )
    require(
        m["before"]["hist"] <= m["before"]["joint"] <= m["before"]["full"],
        "Порядок покупок",
    )
    for k in feed.RULES:
        require(m["half_sales"][k] <= m["before"][k], "Частичный расчет")
        require(
            0
            == f["0"]["failed"][k]
            <= f["1"]["failed"][k]
            <= f["10"]["failed"][k]
            <= n,
            "Цена исполнения",
        )


def check_effects(rows, key, raw, published):
    disclosed = []
    require(set(published) == set(raw) == set(feed.CONTROLS), "Контроли")
    for c in feed.CONTROLS:
        require(set(published[c]) == set(BLOCKS), "Длины блоков")
        for b in BLOCKS:
            result = raw[c][b]
            value = published[c][b]
            require(result["n"] == len(rows), "Число месяцев")
            if c == "hist":
                require(value is None and result["support"][0] < 5, "Скрытый контраст")
            else:
                require(value is not None and min(result["support"]) >= 5, "Опора")
                require(
                    set(value) == {"mean", "low", "high"}
                    and all(
                        isclose(result[q], value[q], rel_tol=0, abs_tol=1e-12)
                        for q in value
                    ),
                    "Выпуск",
                )
        if published[c]["6"] is not None:
            disclosed.append(c)
    for u, v in combinations(disclosed, 2):
        require(
            sum(abs(row[key][u] - row[key][v]) > feed.EPS for row in rows) >= 5,
            "Разность контролей",
        )


def main(root):
    rows = feed.panel(root, with_close=True)
    require(
        len(rows) == 270 and sum(r["ready"] for r in rows) == 205, "Единый календарь"
    )
    a, t, g, m, f = (
        frontier(rows),
        turnover(rows),
        growth(rows),
        liquidity(rows),
        stress(rows),
    )
    check_rows(a, t, m, f, len(rows))
    results = dict(astra=a, sol_1=t, sol_2=g, sol_3=m, sol_4=f)
    for role, metrics in results.items():
        stated = report(role)
        if role in ("sol_1", "sol_2"):
            shown = stated.pop("effects")
            check_effects(
                rows, "turn" if role == "sol_1" else "net", metrics["effects"], shown
            )
            metrics = {k: v for k, v in metrics.items() if k != "effects"}
        require(stated == metrics, role)
    require(a["boosted"] == 1, "Частота влияния второго ограничения")
    tests = {}
    for b in BLOCKS:
        tests[b] = {}
        for c in PRIMARY:
            x, y = t["effects"][c][b], g["effects"][c][b]
            tests[b][c] = dict(
                turnover_pp=[100 * x[k] for k in ("mean", "low", "high")],
                growth_bp=[10000 * y[k] for k in ("mean", "low", "high")],
                passes=joint_gate(x, y),
            )
    combined = all(v["passes"] for v in tests["6"].values())
    output = dict(
        n=len(rows),
        optional=a["optional"],
        floor=a["floor"],
        boosted=a["boosted"],
        limit_bp=-10000 * feed.DELTA,
        tests=tests,
        primary=combined,
        ml="UNKNOWN",
        funding=m,
        stress=f,
        continuous_account="UNKNOWN",
    )
    print(json.dumps(output, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
