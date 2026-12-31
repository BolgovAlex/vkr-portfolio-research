"""Возможность действия по известной части счета при ограничении на выпуск"""

from collections import Counter, defaultdict
from fractions import Fraction as Q
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r151 import feed
from r151.results.astra.api import radius
from r151.results.sol_1.api import measure
from r151.results.sol_2.api import plan
from r151.results.sol_3.api import cash
from r151.results.sol_4.api import frontier

require = feed.require
D = feed.PRIMARY


def impossible(frozen, d):
    """Нарушение при верхней оценке одной позиции даже без комиссии"""
    top = max(frozen, default=Q(0))
    return 10 * (1 + d) * top > 1 - d * sum(frozen, Q(0)) + 2 * d * top


def checked(row, arm, n):
    m = measure(row, arm, D, n)
    r = radius(row, arm, n)
    require(m["ok"] == (r is not None and D <= r), "Радиус")
    p = plan(row, arm, D, n)
    x = cash(row, arm, D, n)
    for k in ("free", "due", "past", "current"):
        require((x[k] < 0) == (k in m["failures"]), "Денежный запас")
    require(not m["ok"] or m["full"], "Полная продажа")
    s = feed.signed(row, n)
    require(m["active"] == any(s), "Действие")
    status = ("CONDITIONAL" if any(s) else "HOLD") if m["ok"] else "BLOCK"
    require(
        p["status"] == status and p["signed"] == (s if m["ok"] else None), "Команда"
    )
    return status


def inspect(row, arm, blocked):
    n = row["plans"][arm]["n"]
    status = checked(row, arm, n)
    f = frontier(row, arm, D)
    require((status != "BLOCK") == (f["status"] == "KEEP"), "Исходный допуск")
    if blocked:
        require(f["status"] == "STOP", "Безусловное нарушение концентрации")
    last = f["n"]
    if f["status"] == "STOP":
        require(
            last is None
            and min(feed.scores(row, feed.scale(row, n, Q(0))).values()) < 0,
            "Ноль покупок",
        )
        return status, "BLOCK"
    if f["status"] == "KEEP":
        require(last == n, "Сохранение")
        return status, status
    require(f["status"] == "TRIM", "Сокращение")
    after = checked(row, arm, last)
    buys = [(b - a, l - a) for a, b, l in zip(row["m"], n, last, strict=True) if b > a]
    lo = max(Q(k, b) for b, k in buys)
    hi = min(Q(k + 1, b) for b, k in buys)
    require(
        after != "BLOCK" and 0 <= lo < hi <= 1 and feed.scale(row, n, lo) == last,
        "Последняя ступень",
    )
    require(
        min(feed.scores(row, feed.scale(row, n, hi)).values()) < 0, "Следующая ступень"
    )
    return status, after


def joint(rows):
    coverage = Counter()
    stats = {b: Counter() for b in (*feed.BOOKS, "ALL")}
    months = defaultdict(set)
    calendar = ((day, b) for day in feed.DAYS for b in feed.BOOKS)
    for row, (day, b) in zip(rows, calendar, strict=True):
        require((row["day"], row["book"]) == (day, b), "Календарь")
        kind = row["plans"]["K"]["status"]
        require(kind == row["plans"]["J"]["status"], "Общий состав")
        coverage[kind] += 1
        if kind != "UNKNOWN":
            continue
        blocked = impossible(row["frozen"], D)
        k, j = (inspect(row, arm, blocked) for arm in feed.ARMS)
        keys = ["states", "impossible" if blocked else "not_excluded"]
        for i, prefix in enumerate(("", "after_")):
            x, y = k[i] == "CONDITIONAL", j[i] == "CONDITIONAL"
            key = "both" if x and y else "only_K" if x else "only_J" if y else "neither"
            keys.append(prefix + key)
            for name, value in (("K", k[i]), ("J", j[i])):
                if value != "BLOCK":
                    keys.append(
                        prefix + name + ("_hold" if value == "HOLD" else "_active")
                    )
        for g in (b, "ALL"):
            stats[g].update(keys)
        for key in keys:
            months[key].add(day)
    require(
        coverage == {"UNKNOWN": 238, "PARTIAL": 54, "FULL": 26}, "Исходное покрытие"
    )
    sol = json.loads((HERE.parent / "results/sol_2/output/summary.json").read_text())[
        "paired_unknown"
    ]
    for book, v in stats.items():
        for key in ("states", "both", "only_K", "only_J", "neither"):
            require(sol[book][key] == v[key], "Охват исходных пар")
    return dict(
        coverage=coverage,
        by_book=stats,
        distinct_months={k: len(v) for k, v in months.items()},
        actual_execution="UNKNOWN",
        actual_quotes="UNKNOWN",
        annual_var="UNKNOWN",
    )


if __name__ == "__main__":
    print(json.dumps(joint(feed.walk(Path(sys.argv[1]))), sort_keys=True, indent=2))
