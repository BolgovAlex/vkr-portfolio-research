"""Допуски по хвостовой потере, исполнение и локальный условный исход"""

from pathlib import Path
from math import fsum, log1p
import json
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r169 import feed
from r169.feed import F, ONE, BUDGET, GRID, EPS, require
from r169.results.astra.api import certify
from r169.results.sol_1.api import frontiers
from r169.results.sol_2.api import outcomes
from r169.results.sol_3.api import funding
from r169.results.sol_4.api import orders


def inputs(rows):
    return tuple(
        dict(
            r,
            books={
                key: {k: v for k, v in b.items() if k != "actual_loss"}
                for key, b in r["books"].items()
            },
        )
        for r in rows
    )


def protected(values):
    require(len(values) == 205, "Окно эффекта")
    return (
        round(10000 * fsum(values) / len(values), 6)
        if sum(abs(v) > 1e-10 for v in values) >= 5
        else None
    )


def audit(rows, book, results):
    a, b, c, d, e = results
    require(
        all(
            (part["active"], part["gap"], part["cut"], part["mix_cut"])
            == (205, a["gap"], a["cut"], a["mix_cut"])
            for part in results
        ),
        "Счетчики",
    )
    require(
        a["certified"] == 205 and a["cut"] <= b["continuous_cut"] <= a["gap"],
        "Сертификаты",
    )
    require(
        e["changed"] == a["cut"] and e["more_turnover"] == d["higher_fee"],
        "Состав и комиссия",
    )
    require(
        c["better"] + c["worse"] + c["same"] == 205
        and d["lost_funding"] == 0
        and d["lower_cash"] == 0,
        "Касса и исход",
    )
    failed = near = steps = prefunded = 0
    effects = []
    for row in rows:
        if not row["ready"]:
            continue
        z = row["books"][book]
        risk = z["risk"]["ROBUST"]
        km, kr = z["k"]["MAX"], z["k"]["ROBUST"]
        m, r = (feed.trade(z, k) for k in (km, kr))
        short = m["alpha"] * risk + m["fee"] > BUDGET
        require(
            short == (km > kr)
            and feed.fits(r, risk)
            and feed.fits(m, z["risk"]["MAX"]),
            "Допуск",
        )
        failed += int(short)
        steps += km - kr
        if not feed.trade(z, GRID)["allowed"] and feed.trade(z, GRID - 1)["allowed"]:
            near += 1
        cash = ONE - sum(z["c"]) - z["e"]
        prefunded += int(cash >= (ONE + F) * r["buys"])
        require(
            cash + (ONE - F) * r["sales"] - (ONE + F) * r["buys"]
            == r["cash"]
            >= m["cash"]
            >= 0,
            "Деньги",
        )

        def growth(plan):
            return plan["cap"] - plan["alpha"] * z["actual_loss"]

        gm, gr = growth(m), growth(r)
        require(min(gm, gr) > 0, "Капитал")
        effects.append(log1p(float((gr - gm) / gm)))
    require(
        steps == b["false_steps"]
        and failed == a["cut"]
        and prefunded == d["prefunded"]["ROBUST"],
        "Проверка решений",
    )
    require(
        sum(v < 0 for v in effects) == c["worse"]
        and sum(v > 0 for v in effects) == c["better"],
        "Знак",
    )
    out = dict(
        active=a["active"],
        gap=a["gap"],
        cut=failed,
        mix_cut=a["mix_cut"],
        false_steps=steps,
        common_cap=b["common_cap"],
        pass_one_step_below=near,
        prefunded=prefunded,
        higher_fee=d["higher_fee"],
        better=c["better"],
        worse=c["worse"],
        hits_max=c["hits"]["MAX"],
        hits_robust=c["hits"]["ROBUST"],
    )
    if book == "H":
        out["mean_log_bp"] = protected(effects)
    return out


def calculate(root):
    closed = feed.panel(root, with_close=True)
    signals = inputs(closed)
    parts = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (certify, frontiers, outcomes, funding, orders),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        result = fn(closed if role == "sol_2" else signals)
        require(result == saved["result"], "Интерфейс " + role)
        parts.append(result)
    return {book: audit(closed, book, [p[book] for p in parts]) for book in feed.BOOKS}


if __name__ == "__main__":
    print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
