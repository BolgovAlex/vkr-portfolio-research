"""Совместный допуск операций при независимой переоценке замороженных позиций"""

from collections import Counter
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r166 import feed
from r166.feed import Q, require
from r166.results.astra.api import bounds
from r166.results.sol_1.api import obstacles
from r166.results.sol_2.api import actions
from r166.results.sol_3.api import cash
from r166.results.sol_4.api import stress


def joint(rows, mode, bp, parts):
    h = Q(bp, 10000)
    a, b, c, d, e = parts
    for part in parts[1:]:
        require(
            all(part[k] == a[k] for k in ("n", "passed", "actions", "buys")),
            "Разные знаменатели или действия",
        )
    require(
        a["n"] == len(rows) and a["lost"] == e["lost"] and c["pending"] == d["pending"],
        "Фиксированная заявка",
    )
    require(a["actions"] + e["gained"] - e["dropped"] == e["rebuilt"], "Смена плана")
    require(
        d["full_short"] == 0 and a["actions"] == c["sales_only"] + a["buys"], "Оплата"
    )
    dates = set()
    count = 0
    for r in rows:
        p = r["plans"][feed.PRIMARY]
        rad = feed.radius(r, p, mode)
        ok = not feed.failures(r, p, mode, bp)
        require(ok == (rad is not None and h <= rad), "Радиус")
        if ok:
            require(
                p["before"] >= 0 and p["after"] >= (p["B"] + h * r["U"]) / 5,
                "Итоговые деньги",
            )
            if p["action"]:
                dates.add(r["day"])
                count += 1
    require((count, len(dates)) == (a["actions"], c["dates"]), "Разные даты")
    return dict(
        n=len(rows),
        actions=count,
        buys=a["buys"],
        impossible=b["impossible"],
        pending=c["pending"],
        half_short=d["half_short"],
        lost=a["lost"],
        rebuilt=e["rebuilt"],
    )


def primary(rows, totals):
    h = Q(feed.PRIMARY, 10000)
    counts = Counter()
    for r in rows:
        p = r["plans"][feed.PRIMARY]
        strict, relaxed = (feed.failures(r, p, m, feed.PRIMARY) for m in feed.MODES)
        require(relaxed <= strict, "Вложенность")
        U = r["U"]

        def breaks(c, cap, base):
            return c * (1 + h) > cap * (base + h * (2 * c - U))

        if relaxed:
            counts["rejected"] += 1
            if (1 + h) * U > feed.STOCK * (1 + h * U) or any(
                breaks(c, feed.ISSUE, 1) for c, _ in r["frozen"]
            ):
                counts["structural"] += 1
        elif not p["action"]:
            counts["empty"] += 1
        elif not strict:
            counts["strict"] += 1
        else:
            require(strict == {"frozen"}, "Отступление")
            goals = [w for c, w in r["frozen"] if breaks(c, w, p["B"])]
            require(goals, "Нет нарушенной цели")
            counts["extra"] += 1
            counts["one"] += int(len(goals) == 1)
            counts["zero"] += int(0 in goals)
    require(
        counts["strict"] == totals["TARGET"]["actions"]
        and counts["strict"] + counts["extra"] == totals["LIMIT"]["actions"],
        "Переходы",
    )
    require(
        counts["structural"] == totals["LIMIT"]["impossible"],
        "Граница при единичном капитале",
    )
    return {
        k: counts[k]
        for k in ("strict", "extra", "one", "zero", "empty", "rejected", "structural")
    }


def calculate(root):
    rows = feed.panel(root)
    outputs = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (bounds, obstacles, actions, cash, stress),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        result = fn(rows)
        require(saved["result"] == result, "Интерфейс " + role)
        outputs.append(result)
    summary = {}
    groups = {}
    for book in feed.BOOKS:
        group = [r for r in rows if r["book"] == book]
        grid = {}
        for bp in feed.BPS:
            grid[str(bp)] = {
                mode: joint(group, mode, bp, [d[book][mode][str(bp)] for d in outputs])
                for mode in feed.MODES
            }
        summary[book] = grid
        groups[book] = primary(group, grid[str(feed.PRIMARY)])
    dates = {
        mode: len(
            {
                r["day"]
                for r in rows
                if r["plans"][feed.PRIMARY]["action"]
                and not feed.failures(r, r["plans"][feed.PRIMARY], mode, feed.PRIMARY)
            }
        )
        for mode in feed.MODES
    }
    return dict(
        rows=len(rows),
        distinct_dates=len({r["day"] for r in rows}),
        action_dates=dates,
        extra_in_both=all(groups[b]["extra"] for b in ("H", "M")),
        primary=groups,
        grid=summary,
    )


if __name__ == "__main__":
    print(
        json.dumps(
            calculate(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False
        )
    )
