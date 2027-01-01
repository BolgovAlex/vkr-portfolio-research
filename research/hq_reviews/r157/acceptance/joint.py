"""Общий расчет по пяти работам, без раскрытия отдельных путей"""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r157 import feed
from r157.feed import require
from r157.results.astra.api import components
from r157.results.sol_1.api import limits
from r157.results.sol_2.api import evaluate
from r157.results.sol_3.api import cash
from r157.results.sol_4.api import overlap


def book(rows, actual):
    n = len(rows)
    require(
        n == len(actual) and all(y["t"] == x["t"] + 1 for x, y in zip(rows, rows[1:])),
        "Даты",
    )
    a = components(rows)
    decision = limits(rows)
    post = evaluate(rows, actual)
    transfer = cash(rows)
    pairing = overlap(rows)
    cut = decision["cut"]
    require(
        cut
        == decision["start"] + decision["peak"] - decision["both"]
        == decision["start"] + decision["peak_only"],
        "Этапы",
    )
    require(
        0
        <= decision["pp10"]
        <= decision["pp5"]
        <= decision["pp1"]
        <= cut
        <= decision["lower_cap"]
        <= n,
        "Размер",
    )
    require(
        cut == pairing["any_r"]
        and a["full"] == pairing["any_full"] == a["separate"] + a["missed_full"],
        "Полное назначение",
    )
    require(a["missed_r"] <= min(a["gap"], cut), "Раздельные проверки")
    for mode in ("any", "disjoint", "ordered"):
        require(
            0 <= pairing[mode + "_r"] <= pairing[mode + "_full"] <= n, "Полная сумма"
        )
    for var in ("_r", "_full"):
        require(
            pairing["ordered" + var]
            <= pairing["disjoint" + var]
            <= pairing["any" + var],
            "Множества связей",
        )
    require(
        transfer["over_r"] <= transfer["changed"] <= cut
        and transfer["peak"] <= min(transfer["changed"], decision["peak"])
        and transfer["over_d"] == 0,
        "Центы",
    )
    require(
        post["end_r"] <= post["start_r"] <= post["dd_r"]
        and post["dd_d"] <= post["dd_s"] <= post["dd_r"],
        "Потери",
    )
    require(
        post["disjoint"] <= post["prevented"] == post["dd_r"] - post["dd_d"] <= cut
        and post["fewer_end"] <= min(post["prevented"], post["worse"]),
        "Предотвращение",
    )
    require(post["better"] + post["worse"] == n - post["equal"] <= cut, "Переоценка")
    return dict(astra=a, sol_1=decision, sol_2=post, sol_3=transfer, sol_4=pairing)


def main(root):
    plans, observed = feed.panel(root, evaluate=True)
    reports = {
        role: json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )["books"]
        for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
    }
    prior = json.loads(
        (HERE.parents[1] / "r156/acceptance/output/joint.json").read_text()
    )["books"]
    aggregate = {}
    for k in feed.BOOKS:
        rows = plans[k]
        require([r["t"] for r in rows] == list(range(60, 259)), "Календарь")
        result = book(rows, observed[k])
        for role, counts in result.items():
            require(reports[role][k] == counts, role)
        post = result["sol_2"]
        require(
            prior[k]["next_year"]["over_r"] == post["end_r"]
            and prior[k]["reduced_on_disputed"] + prior[k]["reduced_elsewhere"]
            == sum(r["changed"] for r in rows),
            "База R156",
        )
        cut = result["sol_1"]
        links = result["sol_4"]
        aggregate[k] = dict(
            n=len(rows),
            decision=cut,
            unaffected_lower_cap=cut["lower_cap"] - cut["cut"],
            overlap_sensitive=links["any_r"] - links["disjoint_r"],
            links=links,
            cash=result["sol_3"],
            missed_separate=result["astra"]["missed_r"],
            next_year=post,
        )
    print(
        json.dumps(
            dict(books=aggregate, adaptive_risk="UNKNOWN"),
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
