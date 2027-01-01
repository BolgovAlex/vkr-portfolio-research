"""Приемка пяти частей проверки встречных сделок одного владельца"""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from r167 import feed
from r167.feed import Q, require
from r167.results.astra.api import frontier
from r167.results.sol_1.api import funding
from r167.results.sol_2.api import ledger
from r167.results.sol_3.api import settlement
from r167.results.sol_4.api import external


def turnover(rows):
    gross = net = removed = 0
    count = 0
    for r in rows:
        a, b = (r["books"][i] for i in "HB")
        p = r["pairs"]["HB"]
        exit_sum = (a["E"] + b["E"]) / 2
        full = exit_sum + sum(abs(x) for v in (a, b) for x in v["d"]) / Q(2)
        out = exit_sum + sum(
            abs(x + y) for x, y in zip(a["d"], b["d"], strict=True)
        ) / Q(2)
        require(
            full - out == 2 * p["X"] and full == p["gross_p"] + p["gross_s"],
            "Сокращение оборота",
        )
        count += int(p["X"] > feed.EPS)
        gross += full
        net += out
        removed += p["saving"]
    require(removed == feed.F * (gross - net), "Комиссия HB")
    return count, round(10000 * (gross - net) / gross) if count >= 5 and gross else None


def combine(pair, parts):
    a, b, c, d, e = parts
    for part in parts:
        require(part["n"] == 270 and part["crossed"] == b["crossed"], "Знаменатели")
    require(
        e["orders_same"] - e["orders_after"] == e["partial"] + 2 * e["full"],
        "Поручения",
    )
    first = {}
    any_found = False
    for pct in feed.GRID:
        key = str(pct)
        g = b["grid"][key]
        for part in parts:
            require(
                all(part["grid"][key][k] == g[k] for k in ("pool_ok", "net_ok")),
                "Разные допуски",
            )
        free = a["grid"][key]["any_alpha"]
        require(
            type(free) is bool and (free or (not any_found and g["net_ok"] < 270)),
            "Одна доля на все даты",
        )
        any_found = free
        levels = [g[mode.lower() + "_ok"] for mode in feed.MODES]
        require(
            levels == sorted(levels) and levels[0] >= 0 and levels[-1] <= 270, "Порядок"
        )
        require(
            [v - u for u, v in zip(levels, levels[1:] + [270], strict=True)]
            == [g[z] for z in ("pool_only", "current_only", "past_only", "failed")],
            "Источники оплаты",
        )
        for mode, ok in zip(feed.MODES, levels, strict=True):
            require(mode not in first or ok == 270, "Рост зачета")
            if ok == 270:
                first.setdefault(mode, pct)
    require(len(first) == 4 and first == d["first_grid"], "Общий зачет")
    return dict(
        n=b["n"],
        crossed=b["crossed"],
        months=b["grid"],
        first_grid=first,
        free_improves=a["improves"],
        benchmark=c["benchmark"],
        rank_changed=c["rank_changed"],
        opposed=e["full"] + e["partial"],
    )


def primary(rows, table):
    pool, now, past = 0, 0, 0
    for r in rows:
        p = r["pairs"]["HB"]
        require(p["K"] == past, "Прошлые комиссии")
        short = (1 + feed.F) * p["gross_p"] - p["C"] - feed.EPS
        gap = short - (1 + feed.F) * p["X"]
        pool += int(short > 0 and gap <= past)
        now += int(short > 0 and gap <= 0)
        past += p["saving"]
    counts = table["months"]["0"]
    require(
        pool == counts["net_ok"] - counts["pool_ok"] and now == counts["current_only"],
        "Основное сравнение",
    )
    crossed, ratio = turnover(rows)
    require(crossed == table["crossed"], "Поддержка")
    return dict(extra=pool, current=now, prior=pool - now, removed_pct_hundredths=ratio)


def calculate(root):
    closed = feed.panel(root, with_close=True)
    signals = tuple({k: v for k, v in r.items() if k != "close"} for r in closed)
    parts = []
    for role, fn in zip(
        ("astra", "sol_1", "sol_2", "sol_3", "sol_4"),
        (frontier, funding, ledger, settlement, external),
        strict=True,
    ):
        saved = json.loads(
            (HERE.parent / "results" / role / "output" / "summary.json").read_text()
        )
        result = fn(closed if role == "sol_2" else signals)
        require(result == saved["result"], "Интерфейс " + role)
        parts.append(result)
    summary = {}
    for pair in feed.PAIRS:
        record = combine(pair, [part[pair] for part in parts])
        h, b = (closed[-1]["close"][i] for i in pair)
        base = (h + b) / 2
        final = base + sum(r["pairs"][pair]["saving"] for r in signals)
        require(
            record["benchmark"] == ((final / base) ** 2 >= Q(1005, 1000) ** 45),
            "Эквивалент роста",
        )

        def sign(x):
            return (x > 0) - (x < 0)

        require(
            record["rank_changed"] == (sign(base - h) != sign(final - h)), "Порядок"
        )
        summary[pair] = record
    return dict(primary=primary(signals, summary["HB"]), pairs=summary)


if __name__ == "__main__":
    print(json.dumps(calculate(Path(sys.argv[1])), sort_keys=True, indent=2))
