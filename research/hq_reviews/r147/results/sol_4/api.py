"""Два защищенных плана при ухудшении цены на один процент"""

from r147 import feed

SLIP_BP = 100
METHODS = ("clip", "ray")
LIMITS = ("D1", "D2", "name", "stock")


def _plans(row):
    new = feed.pair(row, SLIP_BP)
    fixed = {
        arm: None if row[arm] is None else feed.point(row, row[arm]["q"], SLIP_BP)
        for arm in METHODS
    }
    return new, fixed


def reprice(row):
    """Точный пересчет на сигнале и запас прежнего clip"""
    new, fixed = _plans(row)
    if new["status"] == "STOP":
        return {"status": "STOP", "extra": None, "fixed_min": None, "cost_gap": None}
    clip, ray = (new[arm] for arm in METHODS)
    return {
        "status": new["status"], "extra": clip["stock"] - ray["stock"],
        "fixed_min": None if fixed["clip"] is None else min(fixed["clip"]["margins"]),
        "cost_gap": clip["cost"] - ray["cost"],
    }
