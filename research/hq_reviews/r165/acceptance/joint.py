"""Совместный расчет допуска, заявок и денег по группам R165"""

from pathlib import Path
from collections import Counter
import sys
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r165 import feed
from r165.feed import require
from r165.results.astra.api import frontier
from r165.results.sol_1.api import rounding
from r165.results.sol_2.api import orders
from r165.results.sol_3.api import settlement
from r165.results.sol_4.api import execution


def audit(row):
    p = row["plans"]["STEP"]
    require(p["ok"] and p["B"] >= feed.SAFE and p["after"] >= p["B"] / 5, "Запас")
    for start, sale, first, second, qty, unit, weight in zip(
        row["m"],
        p["sell"],
        p["first"],
        p["second"],
        p["q"],
        row["z"],
        row["w"],
        strict=True,
    ):
        require(
            start >= sale
            and start - sale + first + second == qty
            and qty * unit <= weight * p["B"],
            "Количество и доля",
        )
    require(
        row["cash"] == p["before"] + (1 + feed.F) * p["P1"] and p["before"] >= 0,
        "Первая покупка",
    )
    require(
        p["after"]
        == p["before"]
        + (1 - feed.F) * p["sold"]
        - (1 + feed.S) * (1 + feed.F) * p["P2"],
        "Вторая покупка",
    )
    for arm in ("SAFE", "WAIT", "FLOOR"):
        ref = row["plans"][arm]
        if arm != "FLOOR" or ref["ok"]:
            require(
                ref["ok"]
                and all(x >= y for x, y in zip(p["q"], ref["q"], strict=True)),
                "Порядок пакетов",
            )


def combine(n, parts):
    a, b, c, d, e = parts
    require(
        all((p["n"], p["pending"]) == (n, a["pending"]) for p in parts),
        "Число состояний",
    )
    require(
        a["more_safe"] == b["more_safe"] and c["both"] == d["both"], "Допустимые пакеты"
    )
    require(d["full_short"] == 0 and c["full_debit_short"] == a["pending"], "Касса")
    require(a["pending"] + c["first_only"] + c["none"] == n, "Типы заявок")
    require(
        e["within25"] + max(e[k] for k in ("cash", "direction", "issue", "stocks"))
        <= a["pending"],
        "Ухудшение цены",
    )
    return dict(
        n=n,
        more_safe=a["more_safe"],
        more_wait=a["more_wait"],
        floor_rejected=b["rejected"],
        floor_changed=b["changed"],
        pending=a["pending"],
        both=c["both"],
        half_short=d["half_short"],
        full_short=d["full_short"],
        at_11={k: e[k] for k in ("cash", "direction", "issue", "stocks")},
        within25=e["within25"],
    )


def calculate(data):
    rows = feed.panel(data)
    require(
        len({(r["day"], r["book"]) for r in rows}) == 318
        and len({r["day"] for r in rows}) == 106,
        "Календарь",
    )
    outputs = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (frontier, rounding, orders, settlement, execution),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        actual = fn(rows)
        require(saved["result"] == actual, "Интерфейс " + role)
        outputs.append(actual)
    coverage = {}
    for book in feed.BOOKS:
        freq = Counter(r["status"] for r in rows if r["book"] == book)
        require(sum(freq.values()) == 106, "Книга")
        coverage[book] = dict(freq)
    counts = {}
    for status in feed.USABLE:
        group = [r for r in rows if r["status"] == status]
        for r in group:
            for v in r["variants"].values():
                audit(v)
        detail = {}
        for size in feed.SIZES:
            detail[size] = {
                b: combine(
                    coverage[b].get(status, 0),
                    [out[b][status][size] for out in outputs],
                )
                for b in feed.BOOKS
            }
        counts[status] = dict(
            cases=len(group), dates=len({r["day"] for r in group}), by_size=detail
        )
    main = counts["FULL"]["by_size"]["V"]
    decision = (
        "UNKNOWN"
        if any(main[b]["n"] == 0 for b in "HM")
        else ("BOTH" if all(main[b]["more_safe"] > 0 for b in "HM") else "NOT_BOTH")
    )
    return dict(coverage=coverage, groups=counts, step_vs_safe=decision)


if __name__ == "__main__":
    print(
        json.dumps(
            calculate(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False
        )
    )
