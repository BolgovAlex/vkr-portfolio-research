"""R207. Один сигнал, пять заранее заданных размеров и отдельный приход"""

import json
from pathlib import Path
from r202 import feed as old
from r202.feed import (
    require,
    DELAYS,
    sections,
    cost,
    bp,
    FEE,
    BUDGET,
    PASS,
    FAIL,
    UNKNOWN,
)

HERE = Path(__file__).resolve().parent
LIMIT = 10000
CASH = (10000, 50000, 100000, 250000)
MODES = ("Q2000", *(f"USD{v}" for v in CASH))
SYMBOLS = ("AMZN", "INTC", "MSFT")
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r201/shared/signals.json",
        "r202/feed.py",
        "r202/shared/execution.json",
        "r202/shared/marks.json",
    )
)


def signals():
    return json.loads((HERE / "shared/signals.json").read_text(encoding="utf-8"))


def plan(s, mode):
    require(
        mode in MODES and type(s["mid2"]) is int and s["mid2"] > 0, "параметры размера"
    )
    dollars = None if mode == "Q2000" else int(mode[3:])
    n = 2000 if dollars is None else dollars * 200 // s["mid2"]
    require(0 < n <= LIMIT, "размер вне сохраненного диапазона")
    return dict(
        s,
        id=s["signal_id"] + "/" + mode,
        mode=mode,
        dollars=dollars,
        shares=n,
        nominal2=n * s["mid2"],
    )


def plans():
    return {
        p["id"]: p
        for s in signals().values()
        for p in (plan(s, mode) for mode in MODES)
    }


def arrivals():
    ids = json.loads((HERE / "shared/index.json").read_text(encoding="utf-8"))
    by_id = {x["id"]: x for x in old.cases() if x["shares"] == LIMIT}
    require(len(by_id) == 216, "число приходов")
    return {k: [by_id[i] for i in v] for k, v in ids.items()}


def combine(p, rows):
    require(tuple(x["delay_ms"] for x in rows) == DELAYS, "задержки")
    for x in rows:
        require(
            x["shares"] == LIMIT
            and all(
                p[k] == x[k]
                for k in (
                    "signal_id",
                    "symbol",
                    "side",
                    "d",
                    "signal_ns",
                    "mid2",
                    "p0",
                    "safe",
                )
            ),
            "связь снимка",
        )
        require(x["arrival_ns"] == p["signal_ns"] + x["delay_ms"] * 1000000, "время")
    return dict(p, arrivals=rows)


def cases():
    ps = plans()
    by_id = arrivals()
    require(len(ps) == 360 and len(by_id) == 72, "набор")
    for p in ps.values():
        yield combine(p, by_id[p["signal_id"]])


def marks():
    return old.marks()


def quantity(n, row):
    """Точное преобразование границ на снимке в границы для первых n акций"""
    require(type(n) is int and 0 < n <= LIMIT and row["shares"] == LIMIT, "префикс")
    require(
        0 <= row["q0"] <= row["lo"] <= row["visible_hi"] <= row["hi"] <= LIMIT,
        "порядок границ",
    )
    return {k: min(n, row[k]) for k in ("q0", "lo", "visible_hi", "hi")}


def order_status(n, lo, hi):
    require(0 <= lo <= hi <= n, "диапазон")
    return PASS if lo == n else FAIL if hi < n else UNKNOWN
