"""Допустимые доли вложения и совместимость условий оплаты"""

from pathlib import Path
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r163 import feed
from r163.feed import require
from r163.results.astra.api import capacity
from r163.results.sol_1.api import growth
from r163.results.sol_2.api import ledger
from r163.results.sol_3.api import delay
from r163.results.sol_4.api import asymmetry


def upper(flags):
    require(
        len(flags) == len(feed.GRID)
        and all(type(x) is bool for x in flags)
        and flags[0]
        and flags == sorted(flags, reverse=True),
        "Нарушена вложенность по капиталу",
    )
    return feed.GRID[sum(flags) - 1]


def join(left, right):
    return [h and m for h, m in zip(left, right, strict=True)]


def conditions(a, d, p, x):
    sym = a["sym"]
    require(sym == d["sym"], "Срок расчета")
    require(
        sym == join(sym, p["base"]) == join(sym, p["low"]),
        "Оплата гарантированного пути",
    )
    require(d["late"] == join(d["late"], sym), "Дополнительная задержка")
    require(
        a["box"] == [s and n == 0 for s, n in zip(sym, x["extra"], strict=True)],
        "Эффект разных цен",
    )
    return {k: upper(v) for k, v in {**a, "late": d["late"], **p}.items()}


def main(data):
    rows = feed.panel(data)
    a, g, p, d, x = (
        capacity(rows),
        growth(rows),
        ledger(rows),
        delay(rows),
        asymmetry(rows),
    )
    for role, report in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"), (a, g, p, d, x), strict=True
    ):
        prev = HERE.parent / "results" / role / "output" / "summary.json"
        require(report == json.loads(prev.read_text())["result"], role)
    result = {}
    for f in map(str, feed.FEES):
        books = {}
        for b in feed.BOOKS:
            by_rho = {
                r: conditions(a[f][b][r], d[f][b][r], p[f][b][r], x[f][b][r])
                for r in map(str, feed.GRID)
            }
            for k in ("sym", "box", "base", "low", "late"):
                maxima = [v[k] for v in by_rho.values()]
                require(
                    maxima == sorted(maxima) and maxima[-1] == 100,
                    "Доступность выручки",
                )
            books[b] = by_rho
        pair = {}
        for r in map(str, feed.GRID):
            hg = g[f]["HM"][r]
            require(
                join(a[f]["H"][r]["sym"], a[f]["M"][r]["sym"]) == hg["sym"],
                "Оплата пары",
            )
            for ok, tag in zip(hg["sym"], hg["hurdle"], strict=True):
                require(
                    tag in (("BELOW", "AT_LEAST", "UNRESOLVED") if ok else ("STOP",)),
                    "Отказ до расчета роста",
                )
            pair[r] = {
                k: min(books["H"][r][k], books["M"][r][k]) for k in books["H"][r]
            }
        half = {
            k: min(int(r) for r, row in pair.items() if row[k] >= 50) for k in pair["0"]
        }
        result[f] = dict(
            maximum_by_book=books,
            maximum_common=pair,
            minimum_credit_at_half=half,
            growth_tests=sum(v["hurdle"].count("BELOW") for v in g[f]["HM"].values()),
            funded_tests=sum(sum(v["sym"]) for v in g[f]["HM"].values()),
            lost_from_extra_delay=sum(
                sum(b["sym"]) - sum(b["late"])
                for table in d[f].values()
                for b in table.values()
            ),
            lost_from_asymmetry=sum(
                sum(b["sym"]) - sum(b["box"])
                for table in a[f].values()
                for b in table.values()
            ),
        )
    q = result["10"]["maximum_common"]["0"]
    report = dict(
        months=len(rows),
        policy="fixed_fractional_weights",
        grid_pct=feed.GRID,
        half_guaranteed=q["box"] >= 50,
        by_fee=result,
    )
    print(
        json.dumps(
            report, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
