"""Точный пересчет защиты на сохраненном сигнале"""

from r145 import feed

LIMITS = ("cash", "name", "stock")


def _slacks(row, plan):
    return dict(zip(LIMITS, (plan["cash"] - row["D"], plan["name_slack"], plan["stock_slack"]), strict=True))


def _plans(row, fee_bp, slip_bp):
    revised = feed.protect(row, row["D"], fee_bp=fee_bp, slip_bp=slip_bp)
    original = row["guard"]["plan"]
    fixed = None if original is None else feed.point(row, original["scale"], fee_bp=fee_bp, slip_bp=slip_bp)
    return revised, None if fixed is None else _slacks(row, fixed)


def stress(row, fee_bp, slip_bp):
    """Допуск и точная доля плана, а также проверка прежнего количества"""
    revised, slacks = _plans(row, fee_bp, slip_bp)
    new = revised["plan"]
    return {
        "status": revised["status"], "scale": None if new is None else new["scale"],
        "original_pass": None if slacks is None else min(slacks.values()) >= 0,
        "original_slack": None if slacks is None else slacks["cash"],
    }
