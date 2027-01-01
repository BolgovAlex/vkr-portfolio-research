"""Какие выводы сохраняются одновременно на всех общих календарях"""

from pathlib import Path
from math import expm1, fsum, isclose, log
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r162 import feed
from r162.feed import require
from r162.results.astra.api import thresholds
from r162.results.sol_1.api import bounds
from r162.results.sol_2.api import paths
from r162.results.sol_3.api import funding
from r162.results.sol_4.api import concentration


def compare(role, full):
    saved = json.loads(
        (HERE.parent / "results" / role / "output" / "summary.json").read_text()
    )["result"]

    def visit(a, b):
        if isinstance(a, dict):
            require(a.keys() == b.keys(), role + " состав")
            for k, v in a.items():
                visit(v, b[k])
        elif a is None:
            require(role in ("sol_1", "sol_2", "sol_4") or b is None, role + " статус")
        elif isinstance(a, float):
            require(isclose(a, b, abs_tol=1e-12, rel_tol=1e-12), role + " число")
        else:
            require(a == b, role + " счетчик")

    visit(saved, full)
    return saved


def check_range(first, edge, exact):
    eps = feed.EPS
    seq = [
        edge["independent_low"],
        edge["low"],
        exact["exact_low"],
        exact["block_low"],
        exact["block_high"],
        exact["exact_high"],
        edge["high"],
        edge["independent_high"],
    ]
    require(all(v <= w + eps for v, w in zip(seq, seq[1:])), "Вложение календарей")
    require(
        edge["low"] - eps <= edge["base"] <= edge["high"] + eps, "Исходный календарь"
    )
    sign = first["base_sign"]
    require(
        sign == int(edge["base"] > feed.TIE) - int(edge["base"] < -feed.TIE),
        "Исходный знак",
    )
    if sign:
        margin = edge["low"] if sign == 1 else -edge["high"]
        for key, hit in (
            ("lost", margin <= feed.TIE),
            ("reversed", margin < -feed.TIE),
        ):
            k = first[key]
            require((k is not None and 1 <= k <= feed.K) == hit, "Первый бюджет")


def peak_turnover(base, changes, k):
    """Наибольшая годовая разность оборотов при бюджете до k дат"""
    require(len(base) == len(changes) > 0 and 0 <= k <= len(base), "Окно оборота")
    increments = sorted((x for x in changes if x > 0), reverse=True)[:k]
    return (fsum(base) + fsum(increments)) * 12 / len(base)


def limits(rows, f, s, accounts, cash, edge):
    h, m = accounts["H"], accounts["M"]
    require(
        abs(log(h["nav_low"] / m["nav_low"]) - edge["low"]) <= feed.EPS
        and abs(log(h["nav_base"] / m["nav_base"]) - edge["base"]) <= feed.EPS,
        "Капитал",
    )
    use = set(feed.calendar(rows, "HM", f, s))
    base, changes = [], []
    for i, r in enumerate(rows):

        def spread(bp):
            diff = []
            for b in "HM":
                point = r["books"][b]["points"][f, bp]
                diff.append(point["buys"] + point["sells"])
            return diff[0] - diff[1]

        base.append(spread(0))
        changes.append(spread(s) - base[-1])
    for b in feed.BOOKS:
        require(cash[b]["100"]["worst"] == 0, "Полная оплата")
        short = 0
        for i, r in enumerate(rows):
            item = r["books"][b]
            p = item["points"][f, s if i in use else 0]
            short += p["payment"] > item["cash"] + feed.EPS
        require(short == cash[b]["0"]["low"], "Касса на общем минимуме")
        for a in accounts[b]["dd_base"], accounts[b]["dd_low"]:
            require(a <= accounts[b]["dd_worst"] + feed.EPS, "Предел просадки")
    # Сдвиг снижает множители, значит просадка M не меньше исходной
    require(
        all(
            r["books"]["M"]["points"][f, s]["A"] <= r["books"]["M"]["points"][f, 0]["A"]
            for r in rows
        ),
        "Монотонность расходов",
    )
    return dict(
        drawdown_sufficient=h["dd_worst"] - m["dd_base"] <= 0.05 + feed.EPS,
        turnover_ok=peak_turnover(base, changes, feed.K) <= 0.25 + feed.EPS,
        worst_shortfalls={
            b: {q: p["worst"] for q, p in cash[b].items()} for b in (*feed.BOOKS, "ANY")
        },
    )


def main(data):
    rows = feed.panel(data)
    first, edges, accounts, cash, exact = (
        thresholds(rows),
        bounds(rows),
        paths(rows),
        funding(rows),
        concentration(rows),
    )
    compare("astra", first)
    public = compare("sol_1", edges)
    compare("sol_2", accounts)
    compare("sol_3", cash)
    compare("sol_4", exact)
    result = {}
    for f, s in feed.GRID:
        key = f"{f}/{s}"
        for pair in feed.PAIRS:
            check_range(first[key][pair], edges[key][pair], exact[key][pair])
        e = edges[key]["HM"]
        annual = {
            k: 100 * expm1(12 * v / len(rows)) if v is not None else None
            for k, v in public[key]["HM"].items()
        }
        out = dict(
            annual_percent=annual,
            first=first[key]["HM"],
            strict_H=e["low"] > feed.TIE,
            hurdle_possible=e["high"] >= len(rows) * feed.DELTA,
        )
        if s == 10:
            out.update(limits(rows, f, s, accounts[key], cash[key], e))
        result[key] = out
    print(
        json.dumps(
            dict(months=len(rows), budget=feed.K, HM=result),
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
