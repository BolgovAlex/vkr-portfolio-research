"""Допуск целых учебных заявок при независимом недоисполнении продаж"""

from dataclasses import dataclass
from fractions import Fraction as Q
from math import lcm


ZERO = Q(0)
FEE = Q(1, 1000)
KEEP = Q(3, 4)
CHECKS = ("free", "due", "remaining", "issuer", "stocks")
PERMITTED = ("ALLOW", "HOLD")


@dataclass(frozen=True)
class Audit:
    cash_before: Q
    purchases: Q
    sales: Q
    exit: Q
    fee: Q
    capital: Q
    cash_after: Q
    margins: dict

    @property
    def reserve(self):
        return (1 + FEE) * self.purchases


def _requests(row, n):
    held = tuple(shares * z if shares else ZERO for shares, z in zip(row["m"], row["z"], strict=True))
    target = tuple(shares * z if shares else ZERO for shares, z in zip(n, row["z"], strict=True))
    increases = tuple(b - a for a, b in zip(held, target, strict=True))
    purchase = sum((x for x in increases if x > 0), ZERO)
    sale = sum((-x for x in increases if x < 0), ZERO)
    missing = tuple(z if old > new else ZERO for old, new, z in zip(row["m"], n, row["z"], strict=True))
    return held, target, purchase, sale, missing


def _audit(row, held, target, purchases, sales, missing):
    exit_proceeds = row["e"]
    cash_before = 1 - exit_proceeds - sum(held, ZERO)
    unfilled = sum(missing, ZERO)
    fee_full = FEE * (exit_proceeds + purchases + sales)
    fee = fee_full - FEE * unfilled
    capital = 1 - fee
    values = tuple(goal + extra for goal, extra in zip(target, missing, strict=True))
    stock = sum(values, ZERO)
    cash = capital - stock
    surviving = KEEP * (stock - max(values, default=ZERO))
    # Для лимита выпуска неисполнена только продажа проверяемой бумаги
    issuer = min(((1 - fee_full + FEE * extra) / 10 - value
                  for value, extra in zip(values, missing, strict=True)), default=(1 - fee_full) / 10)
    free = cash_before - (1 + FEE) * purchases
    settled = sales - unfilled
    if cash != free + (1 - FEE) * (exit_proceeds + settled):
        raise ValueError("Баланс расчетов")
    margins = dict(
        free=free, due=cash + surviving - row["due"],
        remaining=cash + (1 - FEE) * surviving - row["remaining"],
        issuer=issuer, stocks=Q(4, 5) * capital - stock,
    )
    return Audit(cash_before, purchases, settled, exit_proceeds, fee, capital, cash, margins)


def audits(row, n):
    """Расчет полной поставки и худших запасов по согласованному целому пакету"""
    held, target, purchases, sales, missing = _requests(row, n)
    return (
        _audit(row, held, target, purchases, sales, (ZERO,) * len(n)),
        _audit(row, held, target, purchases, sales, missing),
    )


def _decision(status, signed=None, reasons=()):
    return dict(status=status, signed=signed, reasons=list(reasons))


def _int_vector(values, size):
    return isinstance(values, (tuple, list)) and len(values) == size and all(
        type(item) is int and item >= 0 for item in values
    )


def plan(row, arm, n=None):
    """Подписанные количества доступны только для допустимого полного пакета"""
    if arm not in ("K", "J"):
        raise ValueError("Вариант должен быть K или J")
    source = row["plans"][arm]
    if source["status"] in ("UNKNOWN", "INACTIVE"):
        return _decision(source["status"], reasons=(source["status"],))
    if source["status"] == "STOP":
        return _decision("BLOCK", reasons=("STOP",))
    if source["status"] not in ("FULL", "PARTIAL"):
        raise ValueError("Статус исходного плана")
    if row["e"] > 0 and row.get("exit_confirmed", True) is not True:
        return _decision("UNKNOWN", reasons=("UNCONFIRMED_EXIT",))
    if source["status"] == "PARTIAL":
        return _decision("BLOCK", reasons=("PARTIAL",))

    n = source["n"] if n is None else n
    m, z = row["m"], row["z"]
    if m is None or any(x is None for x in m):
        return _decision("UNKNOWN", reasons=("UNKNOWN_PRICE",))
    if not _int_vector(m, len(z)) or not _int_vector(n, len(z)):
        return _decision("BLOCK", reasons=("INVALID_QUANTITIES",))
    for have, want, price in zip(m, n, z, strict=True):
        if price is None and (have or want):
            return _decision("UNKNOWN", reasons=("UNKNOWN_PRICE",))
        if price is not None and price <= 0:
            return _decision("BLOCK", reasons=("INVALID_PRICE",))

    _, worst = audits(row, n)
    failed = [key for key in CHECKS if worst.margins[key] < 0]
    if failed:
        return _decision("BLOCK", reasons=failed)
    signed = tuple(want - have for have, want in zip(m, n, strict=True))
    return _decision("ALLOW" if any(signed) else "HOLD", signed=signed)


def trim_buys(row, arm, n):
    """Точный пакет при сохранении продаж и сокращении только покупок"""
    original = plan(row, arm, n)
    if original["status"] in PERMITTED:
        return dict(status="KEEP", n=tuple(n), t=Q(1), upper=Q(1), upper_closed=True)
    if original["status"] != "BLOCK" or not set(original["reasons"]) <= set(CHECKS):
        return dict(status="STOP", reasons=original["reasons"])

    bought = tuple(max(0, want - have) for have, want in zip(row["m"], n, strict=True))
    floor = tuple(min(have, want) for have, want in zip(row["m"], n, strict=True))
    base = plan(row, arm, floor)
    if base["status"] not in PERMITTED:
        return dict(status="STOP", reasons=base["reasons"])

    # Все скачки floor(t * bought) лежат на сетке со знаменателем НОК
    size = lcm(*(qty for qty in bought if qty))

    def targets(step):
        return tuple(start + step * qty // size for start, qty in zip(floor, bought, strict=True))

    low, high = 0, size
    while high - low > 1:
        mid = (low + high) // 2
        if plan(row, arm, targets(mid))["status"] in PERMITTED:
            low = mid
        else:
            high = mid
    return dict(status="TRIM", n=targets(low), t=Q(low, size), upper=Q(high, size), upper_closed=False)
