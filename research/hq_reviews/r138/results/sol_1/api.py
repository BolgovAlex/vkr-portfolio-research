"""Структура зафиксированного пакета в долях входящего счета"""

from math import fsum
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r138 import feed


def structure(s, name, method):
    """Доступный остаток исключает выручку от всех текущих продаж"""
    c, e = s["c"], s["e"]
    v = s["plans"][name][method]["v"]
    pairs = tuple(zip(c, v, strict=True))
    kept = fsum(min(old, new) for old, new in pairs)
    bought = fsum(max(0.0, new - old) for old, new in pairs)
    voluntary = fsum(max(0.0, old - new) for old, new in pairs)
    sales = fsum((e, voluntary))
    turnover = fsum((bought, sales))
    fee = feed.FEE * fsum(((1 + feed.SHIFT) * bought, (1 - feed.SHIFT) * sales))
    shift = feed.SHIFT * turnover
    free = fsum((1 - fsum((*c, e)), -(1 + feed.BUY) * bought))
    return dict(
        kept=kept, bought=bought, forced=e, voluntary=voluntary, turnover=turnover,
        fee=fee, shift=shift, free=free,
    )
