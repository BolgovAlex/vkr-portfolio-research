"""Совместная проверка суммы вложения, годового риска и последующего результата"""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r156 import feed
from r156.feed import require
from r156.results.astra.api import growth
from r156.results.sol_1.api import limits
from r156.results.sol_2.api import evaluate
from r156.results.sol_3.api import cash
from r156.results.sol_4.api import friction


def check_costs(costs, n):
    for bp in ("0", "10", "100"):
        c = costs[bp]
        require(0 <= c["both"] <= min(c["cash"], c["risk"]), "Совместные ограничения")
        require(
            c["cash"] + c["risk"] - c["both"] == c["cut"] <= n and not c["residual"],
            "Цена перевода",
        )
    for field in ("cash", "risk", "both", "cut"):
        require(
            0 == costs["0"][field] <= costs["10"][field] <= costs["100"][field],
            "Порядок расходов",
        )


def book(rows, actual):
    n = len(rows)
    require(
        n == len(actual) and all(y["t"] == x["t"] + 1 for x, y in zip(rows, rows[1:])),
        "Даты",
    )
    g = growth(rows)
    risk = limits(rows)
    cents = cash(rows)
    costs = friction(rows)
    result = evaluate(rows, actual)
    result.pop("delta")
    changed = risk["shrunk"]
    require(g["zero"] + g["inside"] + g["full"] == n, "Максимум")
    require(
        g["shrunk"] == changed == risk["over_i"] == risk["affected"] + risk["extra"]
        and not risk["over_r"],
        "Критерий сокращения",
    )
    require(risk["pp10"] <= risk["pp5"] <= risk["pp1"] <= changed, "Величина")
    require(
        cents["over_i"] <= cents["changed_cents"] <= changed and not cents["over_r"],
        "Округление",
    )
    require(
        cents["ceil_over"]
        >= sum(
            (r["z_r"] * feed.CENTS) % 1 != 0 and r["z_r"] * r["q_max"] == feed.LIMIT
            for r in rows
        ),
        "Касание",
    )
    check_costs(costs, n)
    directions = [
        (r["z_i"] - r["z_r"]) * loss for r, loss in zip(rows, actual, strict=True)
    ]
    require(
        result["better"] == sum(v > 0 for v in directions)
        and result["worse"] == sum(v < 0 for v in directions)
        and result["equal"] == directions.count(0),
        "Капитал",
    )
    require(
        result["over_i"] - result["over_r"] == result["prevented"] <= result["better"],
        "Последующие нарушения",
    )
    return dict(astra=g, sol_1=risk, sol_2=result, sol_3=cents, sol_4=costs)


def main(root):
    plans, outcomes = feed.panel(root, evaluate=True)
    reports = {
        role: json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
    }
    prior = json.loads(
        (HERE.parents[1] / "r155/acceptance/output/joint.json").read_text()
    )["books"]
    aggregate = {}
    for k in feed.BOOKS:
        rows = plans[k]
        require([r["t"] for r in rows] == list(range(60, 259)), "Граница выборки")
        joined = book(rows, outcomes[k])
        for role, counts in joined.items():
            require(reports[role]["books"][k] == counts, role)
        risk = joined["sol_1"]
        require(prior[k]["unprotected"] == risk["disputed"], "Спорные даты")
        if k == "H":
            require(
                risk["disputed"] == 48
                and risk["extra"] == 0
                and risk["affected"] == risk["shrunk"],
                "Основная выборка",
            )
            require(
                reports["sol_2"]["delta_h_bp"] is None
                and joined["sol_2"]["support"] < 5,
                "Режим выпуска H",
            )
        aggregate[k] = dict(
            n=len(rows),
            disputed=risk["disputed"],
            reduced_on_disputed=risk["affected"],
            already_safe=risk["disputed"] - risk["affected"],
            reduced_elsewhere=risk["extra"],
            at_least_10pp=risk["pp10"],
            reduced_cents=joined["sol_3"]["changed_cents"],
            ceiling_fails=joined["sol_3"]["ceil_over"],
            costs=joined["sol_4"],
            next_year=joined["sol_2"],
            false_pass_reverse=joined["astra"]["false_pass"],
        )
    print(
        json.dumps(
            dict(books=aggregate, mean_effect_h_bp=None, adaptive_risk="UNKNOWN"),
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
