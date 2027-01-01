"""Сверка вероятности, квантили и годового горизонта без выдачи отдельных окон"""

from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r155 import feed
from r155.results.astra.api import bounds
from r155.results.sol_1.api import quantiles
from r155.results.sol_2.api import evaluate
from r155.results.sol_3.api import cash
from r155.results.sol_4.api import disjoint


def report(role):
    return json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )


def consistent(number, q):
    feed.require(
        0 <= number <= feed.PAIRS and (20 * number <= feed.PAIRS) == (q <= feed.LIMIT),
        "Граница VaR",
    )


def book(rows, outcomes, k):
    n = len(rows)
    feed.require(n == feed.ORIGINS == len(outcomes) == 199, "Окна")
    ext = bounds(rows)
    var = quantiles(rows)
    funds = cash(rows)
    calendar = disjoint(rows)
    for result in (ext, var, funds, calendar):
        feed.require(all(len(vals) == n for vals in result.values()), "Число оценок")
    for i, r in enumerate(rows):
        low, high = ext["low"][i], ext["high"][i]
        left, right = var["low"][i], var["high"][i]
        consistent(low, left)
        consistent(high, right)
        feed.require(
            low
            <= calendar["low"][i]
            <= calendar["ordered"][i]
            == r["bad_adj"]
            <= calendar["high"][i]
            <= high,
            "Вложение связей",
        )
        feed.require(
            low * feed.PAIRS <= r["bad_ind"] <= high * feed.PAIRS, "Независимость"
        )
        feed.require(
            all(
                left <= q <= right for q in (r["q_ind"], r["q_adj"], var["aligned"][i])
            ),
            "Диапазон VaR",
        )
        for pct in (10, 20):
            consistent(funds[str(pct)][i], (1 - Q(pct, 100)) * right)
        feed.require(funds["20"][i] <= funds["10"][i] <= high, "Масштаб")
    score = evaluate(rows, outcomes)
    feed.require(
        score["delta"] == score["score_ind"] - score["score_adj"], "Разность штрафов"
    )
    paired = sum(r["q_adj"] <= feed.LIMIT for r in rows)
    indep = sum(r["q_ind"] <= feed.LIMIT for r in rows)
    unprotected = sum(
        r["q_ind"] <= feed.LIMIT < v for r, v in zip(rows, var["high"], strict=True)
    )
    protected = sum(v <= feed.LIMIT for v in var["high"])
    feed.require(unprotected == indep - protected, "Знаменатели")
    no_overlap = sum(20 * v <= feed.PAIRS for v in calendar["high"])
    given = next(x for x in report("astra")["totals"] if x["book"] == k)
    feed.require(
        (unprotected, protected)
        == (given["independent_unprotected"], given["always_pass"]),
        "Основной результат",
    )
    feed.require(
        no_overlap == report("sol_4")["books"][k]["disjoint_all_pass"],
        "Запрет общих месяцев",
    )
    scored = report("sol_2")["books"][k]
    for key in ("over_adj", "over_ind", "over_limit"):
        feed.require(score[key] == scored[key], "Строгие превышения")
    delta = scored["delta_bp"]
    if scored["score_status"] == "OK":
        feed.require(abs(Q(delta) - 10000 * score["delta"]) <= Q(1, 2000000), "Штраф")
    else:
        delta = "UNKNOWN"
    return dict(
        n=n,
        adjacent=paired,
        independent=indep,
        all_links=protected,
        unprotected=unprotected,
        all_disjoint=no_overlap,
        matched_rank=sum(v <= feed.LIMIT for v in var["aligned"]),
        external_10=sum(z <= 2 for z in funds["10"]),
        external_20=sum(z <= 2 for z in funds["20"]),
        score_difference_bp=delta,
        over_adj=score["over_adj"],
        over_ind=score["over_ind"],
        over_limit=score["over_limit"],
    )


def joint(root):
    panel, outcomes = feed.panel(root, evaluate=True)
    stats = {k: book(panel[k], outcomes[k], k) for k in feed.BOOKS}
    return dict(
        books=stats,
        primary_H=stats["H"]["unprotected"] > 0,
        compatible_account_states="UNKNOWN",
        independent_advantage="UNKNOWN",
        adaptive_annual_var="UNKNOWN",
    )


if __name__ == "__main__":
    print(json.dumps(joint(Path(sys.argv[1])), sort_keys=True, indent=2))
