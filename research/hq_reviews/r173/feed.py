"""Калибровка разности двух готовых составов на отложенных по времени наблюдениях"""

from hashlib import sha256
import json
from math import isfinite, fsum
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import numpy as np
from r143.results.sol_1.api import block_indices
from r172 import feed as previous
from r172.feed import Q, F, ONE, ZERO, EPS, DELTA, require, support

WARM = 24
MODELS = ("ZERO", "MEAN", "RAW_H", "RAW_B", "CAL_H", "CAL_HB")
CONTROLS = ("CAL_H", "MEAN")
DECISIONS = ("CAL_H", "H")


def choose(score):
    require(isfinite(score), "Прогноз")
    return "B" if score > EPS else "H"


def sign(choices, control):
    return int(choices["CAL_HB"] == "B") - int(choices[control] == "B")


def align(rows, records):
    history = []
    joined = []
    for row, item in zip(rows, records, strict=True):
        day = row["day"]
        pair = row["pairs"]["BH"]
        ready = row["ready"]
        require(item["day"] == day and item["ready"] == ready, "Привязка")
        past = [e for e in history if e < day]
        require(
            item["n"] == len(past) and item["last"] == (past[-1] if past else None),
            "Зрелость",
        )
        fit = item["fit"]
        require((fit is not None) == (ready and len(past) >= WARM), "Прогрев")
        choices = None
        if fit is not None:
            pred = fit["pred"]
            require(
                set(pred) == set(MODELS) and all(map(isfinite, pred.values())), "Модели"
            )
            require(
                pred["ZERO"] == 0
                and pred["RAW_H"] == pair["pred"]["H"]
                and pred["RAW_B"] == pair["pred"]["B"],
                "Входы",
            )
            require(
                pred["CAL_H"] == pred["MEAN"] + fit["alpha"] * fit["u"]
                and pred["CAL_HB"] == pred["CAL_H"] + fit["beta"] * fit["v"],
                "Калибровка",
            )
            choices = {key: choose(pred[key]) for key in ("CAL_H", "CAL_HB")}
            choices["H"] = "H"
        joined.append(
            dict(
                day=day,
                end=row["end"],
                ready=ready,
                n=item["n"],
                last=item["last"],
                fit=fit,
                choices=choices,
                pair=pair,
            )
        )
        if ready:
            history.append(row["end"])
    return tuple(joined)


def panel(root):
    root = Path(root)
    raw = (root.parent / "r173" / "predictions.json").read_bytes()
    require(
        sha256(raw).hexdigest() == (HERE / "local.sha256").read_text().split()[0],
        "Версия калибровки",
    )
    rows = align(previous.panel(root), json.loads(raw))
    require(
        len(rows) == 270
        and sum(r["ready"] for r in rows) == 205
        and 0 < sum(r["fit"] is not None for r in rows) <= 181,
        "Календарь",
    )
    return rows


def counts(rows):
    return dict(
        months=len(rows),
        active=sum(r["ready"] for r in rows),
        evaluated=sum(r["fit"] is not None for r in rows),
        picks_b=sum(
            r["choices"] is not None and r["choices"]["CAL_HB"] == "B" for r in rows
        ),
    )


def exposed(values):
    return support([x for x in values if x is not None]) >= 5


def aggregate(values, scale):
    valid = [x for x in values if x is not None]
    return round(scale * fsum(valid) / len(valid), 6) if exposed(valid) else None


def interval(values, block=12):
    """Парный интервал по календарю с новым знаменателем в каждом повторе"""
    require(
        block in (6, 12, 24) and len(values) == len(previous.DAYS) - 1,
        "Календарь интервала",
    )
    indices = block_indices(len(values), block)
    active = np.array([v is not None for v in values])
    x = np.array([0.0 if v is None else v for v in values], dtype=float)
    n = int(active.sum())
    counts = active[indices].sum(axis=1)
    require(
        n > 0 and counts.min() > 0 and np.isfinite(x).all(), "Нет опоры для интервала"
    )
    means = x[indices].sum(axis=1) / counts
    order = np.argsort(means, kind="stable")
    lo, hi = np.quantile(means, (0.025, 0.975), method="linear")
    support = []
    for p in (0.025, 0.975):
        pos = (len(order) - 1) * p
        i = int(pos)
        members = indices[order[i]]
        if pos > i:
            members = np.union1d(members, indices[order[i + 1]])
        support.append(int(np.count_nonzero(np.abs(x[np.unique(members)]) > EPS)))
    return dict(
        n=n,
        mean=fsum(x) / n,
        low=float(lo),
        high=float(hi),
        support=(int(np.count_nonzero(np.abs(x) > EPS)), *support),
    )


def estimate(values, block, scale):
    require(
        len(values) == 270 and all(v is None or isfinite(v) for v in values),
        "Календарь",
    )
    stats = interval(values, block)
    if min(stats["support"]) < 5:
        return None
    return {key: round(scale * stats[key], 6) for key in ("mean", "low", "high")}
