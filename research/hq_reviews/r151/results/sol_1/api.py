"""Условный допуск известной части портфеля"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r151 import feed


def measure(row, arm, d, n=None):
    target = row["plans"][arm]["n"] if n is None else n
    active = any(order is not None and order != 0 for order in feed.signed(row, target))
    robust = feed.scores(row, target, d, short=True)
    failures = tuple(key for key in feed.CHECKS if robust[key] < 0)
    full = all(value >= 0 for value in feed.scores(row, target, d, short=False).values())
    return dict(ok=not failures, active=active, full=full, failures=failures)
