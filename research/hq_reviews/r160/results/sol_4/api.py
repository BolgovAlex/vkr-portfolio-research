"""Допуск покупок по подтверждениям продаж в учебной модели R160"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r160 import feed

BP_SCALE = 10_000
FEE_BP = 10


def _ceilings(s, p):
    denominator = BP_SCALE**2
    buy_slope = feed.value(s.price, p.buy) * (BP_SCALE + FEE_BP)
    sale_slope = feed.value(s.price, p.sell) * (BP_SCALE - FEE_BP)
    slope = buy_slope + sale_slope
    capital = s.nav * denominator - p.turn * FEE_BP * BP_SCALE
    conditions = {
        "cash": (s.cash * denominator - buy_slope * BP_SCALE, buy_slope),
        "stock": (4 * capital - 5 * p.stock * denominator, 4 * slope),
        "issue": (capital - 10 * p.largest * denominator, slope),
        "nav": (capital - 1, slope),
    }
    # Для строго положительного NAV целый числитель должен быть не меньше единицы
    return {
        "price_range": BP_SCALE,
        **{name: gap // drop for name, (gap, drop) in conditions.items() if drop},
    }


def release(s, p, sold):
    """Вернуть разрешенные покупки и гарантированный целый сдвиг цены"""
    feed.validate(s)
    if not isinstance(p, feed.Order) or not feed.vector(p.buy) or not feed.vector(p.sell):
        raise ValueError("STOP пакет")
    canonical = feed.order(s, p.q)
    if not canonical.ok or canonical != p:
        raise ValueError("STOP пакет не соответствует допустимому плану счета")
    p = canonical

    if sold is None:
        status = "UNKNOWN"
    elif not feed.vector(sold) or any(
        actual > planned for actual, planned in zip(sold, p.sell, strict=True)
    ):
        raise ValueError("STOP подтверждение продаж")
    else:
        status = "RELEASE" if sold == p.sell else "WAIT"

    return {
        "status": status,
        "buy": p.buy if status == "RELEASE" else feed.ZERO,
        "max_bp": min(_ceilings(s, p).values()),
    }
