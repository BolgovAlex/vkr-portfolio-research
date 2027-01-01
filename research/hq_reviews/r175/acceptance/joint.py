"""Общий расчет по протоколу R175"""

from pathlib import Path
import sys
import json
from fractions import Fraction

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from app import feed, replay

U = feed.UNIT
require = feed.require


def check_case(k, early, bp):
    trail = replay(k, early, bp)
    rows = {r["label"]: r for r in trail if r["label"] != "close"}
    first, buy, last = rows["buy_I"], rows["buy_M"], trail[-1]
    cash = 35900 * U - 100100000 * k + 23976 * U * early
    require(
        rows["buy_J"]["state"]["cash"] == cash - 80 * (10000 + bp) * 10010,
        "Касса перед покупками",
    )
    m = min(79, max(0, cash // ((10000 + bp) * 10010) - 240))
    sold = min(50, m)
    require(
        first["fill"]["qty"] == k and first["fill"]["fee"] == k * 100000,
        "Подтверждение I",
    )
    require(all(rows["buy_" + s]["fill"]["qty"] == 80 for s in "JKL"), "Покупки J-L")
    require(
        buy["submitted"] == buy["fill"]["qty"] == m
        and rows["sale_M"]["fill"]["qty"] == -sold,
        "Количество M",
    )
    fees = (240 + k) * 100000 + (240 + m) * (10000 + bp) * 10 + sold * 97000
    total = (100000 + 4 * k - 3 * m) * U - fees - bp * (240 + m) * feed.CENT
    final = last["state"]
    require(
        final["fees"] == fees and last["nav"] == total,
        "Баланс через расходы и переоценку",
    )
    require(
        final["due"] == {"sale_M": sold * 96903000} and final["qty"]["M"] == m - sold,
        "Открытая выручка и количество",
    )
    for row in trail:
        stock = sum(
            q * row["prices"][s] * feed.CENT for s, q in row["state"]["qty"].items()
        )
        require(
            row["risk"]["ROBUST"] == Fraction(121 * stock, 1900 * row["nav"]),
            "Худшая смесь",
        )
    return dict(
        k=k,
        early=early,
        bp=bp,
        cash_before_J=cash,
        M=m,
        sold=sold,
        es_fraction=str(buy["risk"]["ROBUST"]),
        flags=buy["flags"],
        fees=fees,
        final_cash=final["cash"],
        final_due=sum(final["due"].values()),
        final_nav=total,
    )


def study():
    cases = {key: check_case(*key) for key in feed.cases()}
    primary = [cases[key] for key in feed.PRIMARY]
    effects = [primary[i]["M"] - primary[i + 1]["M"] for i in (0, 2)]
    require(len(cases) == 648 and effects == [1, 41], "Основной эффект")
    thresholds = []
    for bp in feed.BPS:
        pairs = [(cases[k, True, bp], cases[k, False, bp]) for k in range(81)]
        require(all(a["M"] == 79 for a, b in pairs), "Ранний пакет")
        full = [b["k"] for a, b in pairs if b["M"] == 79]
        crosses = [
            a["k"]
            for a, b in pairs
            if b["M"] < 79 and a["flags"]["tail"] and not b["flags"]["tail"]
        ]
        require(
            full == list(range(len(full))) and crosses == list(range(min(crosses), 81)),
            "Порог",
        )
        thresholds.append(
            dict(
                bp=bp,
                last_full_late=max(full),
                first_new_es_breach=min(crosses),
                new_es_breaches=len(crosses),
                reduced_late=81 - len(full),
            )
        )
    return dict(
        cases=len(cases),
        money="micro-USD",
        primary=primary,
        early_minus_late_M=effects,
        interaction_M=effects[1] - effects[0],
        paired=len(cases) // 2,
        thresholds=thresholds,
        restored_package=sum(t["reduced_late"] for t in thresholds),
        restored_with_new_es_breach=sum(t["new_es_breaches"] for t in thresholds),
        breaches_after_buy_M={
            str(early): {
                name: sum(
                    v["flags"][name] for v in cases.values() if v["early"] == early
                )
                for name in ("stock", "issue", "tail")
            }
            for early in (True, False)
        },
    )


if __name__ == "__main__":
    try:
        data = study()
        raw = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
        if len(sys.argv) == 2 and sys.argv[1] == "--emit":
            sys.stdout.buffer.write(raw)
        else:
            require(
                len(sys.argv) == 1 and (HERE / "output/joint.json").read_bytes() == raw,
                "Отличия от опубликованного расчета",
            )
            print(
                "MATCH R175",
                data["cases"],
                data["interaction_M"],
                data["restored_with_new_es_breach"],
            )
    except (ValueError, KeyError) as error:
        sys.exit(f"STOP - {error}")
