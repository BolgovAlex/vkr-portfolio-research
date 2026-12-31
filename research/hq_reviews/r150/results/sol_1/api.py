"""Подписанные заявки и запасы на сигнале"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r150 import feed


def measure(row, arm, n=None):
    plan = row["plans"][arm]
    if plan["status"] not in feed.USABLE:
        return None
    target = plan["n"] if n is None else n
    signed = tuple(wanted - held for wanted, held in zip(target, row["m"], strict=True))
    full = all(gap >= 0 for gap in feed.scores(row, target, short=False).values())
    robust = feed.scores(row, target, short=True)
    failed = tuple(key for key in feed.CHECKS if robust[key] < 0)
    return dict(signed=signed, sales=any(d < 0 for d in signed), full=full, robust=not failed, failed=failed)
