"""Совместимость и собственное отставание линейного шага R161"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r161 import feed


STATUS = ("YES", "NO", "UNKNOWN")


def same(p, q):
    return max((abs(a - b) for a, b in zip(p, q, strict=True)), default=0) <= feed.EPS


def own_status(row, model):
    low, high = row["limits"][model]
    linear = row["f"][model][model]
    return feed.classify((max(0.0, low - linear - feed.PAD),
                          max(0.0, high - linear + feed.PAD)))


def curvature(rows):
    """Вернуть счетчики H и B на датах с выбором"""
    result = {
        m: dict(changed=0, own_fail=0, linear_status=dict.fromkeys(STATUS, 0),
                exact_status=dict.fromkeys(STATUS, 0))
        for m in feed.LAWS
    }
    for row in rows:
        if not row["choice"]:
            continue
        for model, counts in result.items():
            exact = "X" + model
            counts["changed"] += not same(row["p"][model], row["p"][exact])
            counts["own_fail"] += own_status(row, model) == "NO"
            counts["linear_status"][feed.classify(row["regrets"][model])] += 1
            counts["exact_status"][feed.classify(row["regrets"][exact])] += 1
    return result
