"""Точная цель Марковица и резерв одной вымышленной покупки"""

from fractions import Fraction as F
from math import floor
from typing import cast


FEES = (3, 10)
CENT_MICRO = 10_000
GAMMA = 3
TOTAL_CAP = F(4, 5)
NAME_CAP = F(1, 10)
TARGET_FIELDS = ("bp", "up_bp", "down_bp", "capital_micro", "price_cents")
PACKET_FIELDS = ("bp", "cash_micro", "desired", "mark_cents")


def cap_bounds(fee: F) -> tuple[F, F]:
    return TOTAL_CAP / (1 + TOTAL_CAP * fee), NAME_CAP / (1 + NAME_CAP * fee)


def two_moments(up_bp: int, down_bp: int) -> tuple[F, F]:
    return F(up_bp + down_bp, 20_000), F(up_bp - down_bp, 20_000) ** 2


def continuous_target(mean: F, variance: F, fee: F) -> tuple[F, str]:
    cap = min(cap_bounds(fee))
    slope = mean - fee
    curvature = GAMMA * variance
    if slope <= 0:
        return F(0), "ZERO"
    if slope >= curvature * cap:
        return cap, "CAP"
    return slope / curvature, "INNER"


def buy_limit(mark_cents: int) -> int:
    return 105 * mark_cents // 100


def cost_per_share(bp: int, limit_cents: int) -> int:
    return limit_cents * (CENT_MICRO + bp)


def refuse(status: str, reason: str) -> dict:
    return dict(status=status, reason=reason)


def process(request: dict) -> dict:
    """Проверить поля и выполнить одну из двух изолированных операций"""
    if not isinstance(request, dict) or request.get("op") not in ("target", "packet"):
        return refuse("STOP", "ожидается запрос target или packet")
    target = request["op"] == "target"
    fields = TARGET_FIELDS if target else PACKET_FIELDS
    raw: dict[str, object] = {name: request.get(name) for name in fields}
    if any(value is not None and type(value) is not int for value in raw.values()):
        return refuse("STOP", "числовые поля должны быть целыми")
    if raw["bp"] is not None and raw["bp"] not in FEES:
        return refuse("STOP", "ставка должна быть 3 или 10 б.п.")
    if any(value is None for value in raw.values()):
        return refuse("UNKNOWN", "отсутствует обязательное числовое поле")
    values = cast(dict[str, int], raw)
    bp = values["bp"]
    if target:
        up, down, capital, price = (values[key] for key in TARGET_FIELDS[1:])
        if not up > down > -10_000 or capital <= 0 or price <= 0:
            return refuse("STOP", "неверные исходы, капитал или цена")
        x, boundary = continuous_target(*two_moments(up, down), F(bp, 10_000))
        return dict(status="OK", x=str(x), shares=floor(x * capital / (price * CENT_MICRO)), boundary=boundary)
    cash, desired, mark = (values[key] for key in PACKET_FIELDS[1:])
    if cash < 0 or desired < 0 or mark <= 0:
        return refuse("STOP", "неверная касса, количество или отметка")
    limit = buy_limit(mark)
    unit_reserve = cost_per_share(bp, limit)
    sent = min(desired, cash // unit_reserve)
    return dict(status="OK", limit_cents=limit, sent=sent, reserve_micro=sent * unit_reserve)
