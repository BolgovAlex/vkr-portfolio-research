"""Сигналы и прежние исходы по отдельности. Новых торговых расчетов нет."""

import csv
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHARED = HERE / "shared/signals.csv"
INPUTS = ("r186/feed.py", "r186/shared/cases.csv")
SIZES = (100, 500, 2000, 10000)
OFFSETS = (0, 10, 100)
DELAYS = (0, 100, 1000)
PASS, FAIL, UNKNOWN = "PASS", "FAIL", "UNKNOWN"


def signals():
    """Только информация на сигнале, без полей исполнения."""
    out = []
    with SHARED.open(encoding="utf-8", newline="") as src:
        for r in csv.DictReader(src):
            out.append(
                dict(
                    signal_id=r["signal_id"],
                    symbol=r["symbol"],
                    side=r["side"],
                    signal_ns=int(r["signal_ns"]),
                    mid_usd=Q(r["mid_usd"]),
                    best_usd=Q(r["best_usd"]),
                    limits={b: Q(r[f"limit_{b}_usd"]) for b in OFFSETS},
                )
            )
    return out


def key(r):
    return r["symbol"], r["signal_ns"], r["side"]


def tasks():
    """Каждая задача содержит девять альтернатив, по три на отступ."""
    from r186 import feed as previous

    index = {key(s): s for s in signals()}
    grouped = {}
    for r in previous.cases():
        s = index[key(r)]
        task_id = f"{s['signal_id']}-{r['shares']}"
        task = grouped.setdefault(
            task_id, dict(task_id=task_id, signal=s, shares=r["shares"], orders={})
        )
        task["orders"].setdefault(r["offset_bp"], []).append(r)
    for task in grouped.values():
        for group in task["orders"].values():
            group.sort(key=lambda r: r["delay_ms"])
    return sorted(
        grouped.values(), key=lambda t: (t["signal"]["signal_id"], t["shares"])
    )


def outcome(r, full=True):
    """Три статуса по исходному критерию, без догадки о цене вне снимка."""
    if r["q_lo"] == 0 or (full and r["q_hi"] < r["shares"]):
        return FAIL
    if r["total_bps_signal"] > 10:
        return FAIL
    if r["scope"] == "VISIBLE_ONLY":
        return UNKNOWN
    return PASS


def reduce_status(items, *, required, other):
    values = set(items)
    if not values or not values <= {PASS, FAIL, UNKNOWN}:
        raise ValueError("STOP statuses")
    if other in values:
        return other
    return UNKNOWN if UNKNOWN in values else required


def all_of(items):
    return reduce_status(items, required=PASS, other=FAIL)


def any_of(items):
    return reduce_status(items, required=FAIL, other=PASS)


def fixed(task, full=True):
    """Статус каждого неизменного отступа на трех задержках."""
    return {b: all_of(outcome(r, full) for r in task["orders"][b]) for b in OFFSETS}
