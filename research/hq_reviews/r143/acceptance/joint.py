"""Сопоставление переносов между бумагами на исходных состояниях B"""

import json
from itertools import combinations
from math import fsum, log
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r143 import feed
from r143.results.astra.api import bound
from r143.results.sol_1.api import estimate
from r143.results.sol_2.api import attribution
from r143.results.sol_3.api import cash
from r143.results.sol_4.api import stress

require = feed.require
EPS = feed.EPS


def support(columns):
    for series in columns:
        require(sum(abs(x) > EPS for x in series) >= 5, "Недостаточно вкладов")
    for a, b in combinations(columns, 2):
        require(
            sum(abs(x - y) > EPS for x, y in zip(a, b, strict=True)) >= 5,
            "Разность агрегатов",
        )


def check_gains(hist, full, relative):
    # Из двух разностей восстанавливается также equal относительно B
    equal = [a - b for a, b in zip(hist, relative, strict=True)]
    support((hist, full, relative, equal))


def public_ceiling(arm, value, bounds):
    reference = next(b for b in bounds if b["arm"] == arm)
    for name in ("endpoint", "upper"):
        require(
            reference[name + "_status"] == "OK"
            and abs(reference[name + "_log_bp"] - value * 10000) <= 1e-7,
            "Запрет публикации границы",
        )
    return round(value * 10000, 6)


def funded(rows, fee, slip):
    count = 0
    for row in rows:
        base = cash(row, "base", fee, slip)
        require(base["fraction"] is not None, "Недостаток даже с продажами")
        for arm in ("hist", "equal"):
            alt = cash(row, arm, fee, slip)
            require(
                alt["fraction"] is not None
                and all(abs(alt[k] - v) <= EPS for k, v in base.items()),
                "Изменилась потребность в деньгах",
            )
        count += base["fraction"] == 0
    return count


def over_limit(row, control):
    s = stress(row, control, 0.0001)
    target = row["goals"]["hist"]
    cap = 1 - row["fee"] - s["debit"]
    require(cap > 0 and s["debit"] >= 0, "Капитал")
    return max(target, default=0) > 0.1 * cap + EPS or fsum(target) > 0.8 * cap + EPS


def combine(rows):
    scope = dict(months=len(rows), ready=sum(r["ready"] for r in rows))
    require(
        scope == dict(months=270, ready=205)
        and rows[0]["day"] == "1996-12-31"
        and rows[-1]["end"] == "2019-06-28",
        "Граница данных",
    )
    transfers = [
        fsum(row["groups"][side]["moved"] for side in ("buy", "sell")) for row in rows
    ]
    scope.update(
        matched=sum(x > 0 for x in transfers), material=sum(x > EPS for x in transfers)
    )

    def published(role):
        return json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )

    for role in ("astra", "sol_1", "sol_2", "sol_3", "sol_4"):
        require(published(role)["scope"] == scope, "Панель " + role)

    main = {}
    for control in ("equal", "base"):
        effect = estimate(rows, "hist", control)
        parts = attribution(rows, control)
        measured = fsum(
            log(stress(r, control, 0)["factor"] / r["g"][control]) for r in rows
        ) / len(rows)
        require(
            abs(parts["buys"] + parts["sells"] - effect["mean"]) <= EPS
            and abs(measured - effect["mean"]) <= EPS,
            "Связь результатов",
        )
        failures = sum(over_limit(r, control) for r in rows)
        report = next(
            s
            for s in published("sol_4")["scenarios"]
            if s["control"] == control and s["price_bps"] == 1
        )
        require(failures == report["limit_any"], "Потолки после списания")
        report0 = next(
            s
            for s in published("sol_4")["scenarios"]
            if s["control"] == control and s["price_bps"] == 0
        )
        require(
            report0["status"] == "OK"
            and report0["mean_log_bps"] == round(effect["mean"] * 10000, 6),
            "Запрет публикации средней",
        )
        main[control] = dict(
            mean_log_bp=round(effect["mean"] * 10000, 6),
            passes=effect["mean"] >= feed.DELTA and effect["low"] > 0,
            over_limit_at_one_bp=failures,
        )

    ceiling = {}
    gains = []
    for arm in ("hist", "full"):
        result = bound(rows, arm)
        d = [(r["g"][arm] - r["g"]["base"]) / r["g"]["base"] for r in rows]
        gains.append([log(r["g"][arm] / r["g"]["base"]) for r in rows])
        require(
            abs(result["tangent0"] - fsum(d) / len(rows)) <= EPS
            and result["tangent1"] > 0
            and result["upper"] == result["endpoint"]
            and abs(result["upper"] - fsum(gains[-1]) / len(rows)) <= EPS,
            "Нет максимума на правом конце",
        )
        require(result["upper"] + EPS < feed.DELTA, "Порог не исключен")
        ceiling[arm] = public_ceiling(
            arm, result["upper"], published("astra")["bounds"]
        )
    require(abs(ceiling["hist"] - main["base"]["mean_log_bp"]) < 1e-6, "Вклад против B")
    gains.append([log(r["g"]["hist"] / r["g"]["equal"]) for r in rows])
    check_gains(*gains)
    return dict(
        scope=scope,
        hist_minus=main,
        threshold_log_bp=round(feed.DELTA * 10000, 6),
        qualifies=all(t["passes"] for t in main.values()),
        maximum_vs_fixed_B_log_bp=ceiling,
        cash_before_sales=dict(
            original=funded(rows, feed.FEE, 0), stress=funded(rows, 0.001, 0.001)
        ),
        linked_strategy="UNKNOWN",
        submission="STOP",
    )


if __name__ == "__main__":
    print(
        json.dumps(
            combine(tuple(feed.walk(Path(sys.argv[1])))), indent=2, sort_keys=True
        )
    )
