"""Ценовой допуск исходного C и сводка пересчитанных пакетов"""

from math import fsum

from r154.feed import FEE_BP, SLIPS
from r161 import feed

STATUSES = ("YES", "NO", "UNKNOWN")
FROZEN = ("frozen_cash", "frozen_stock", "frozen_issue")
FEE = FEE_BP / 10_000


def _checks(row):
    """Запас в долях входящей стоимости и его расход на единицу сдвига"""
    buys = fsum(row["p"]["C"])
    sales = row["sales"]
    x = row["x"]["C"]
    capital = row["A"]
    feed.require(
        capital > 0 and abs(capital - (1 - row["a"] * buys - row["b"] * sales)) <= feed.EPS,
        "Капитал после оплаты",
    )
    purchase_slope = (1 + FEE) * buys
    capital_slope = purchase_slope + (1 - FEE) * sales
    return (
        (row["cash"] - (1 + row["a"]) * buys, purchase_slope),
        (0.8 * capital - fsum(x), 0.8 * capital_slope),
        (0.1 * capital - max(x, default=0), 0.1 * capital_slope),
    )


def _breaches(checks, slip_bp):
    shift = slip_bp / 10_000
    return tuple(reserve - shift * slope < -feed.EPS for reserve, slope in checks)


def friction(panels):
    """Сравнить замороженный C и новые решения на общем календаре"""
    feed.require(set(panels) == set(SLIPS), "Сетка сдвигов")
    base = panels[0]
    calendar = tuple((row["day"], row["end"]) for row in base)
    feed.require(bool(calendar) and len(set(calendar)) == len(calendar), "Календарь проб")
    frozen = tuple(_checks(row) for row in base)

    result = {}
    for bp in SLIPS:
        rows = panels[bp]
        feed.require(tuple((row["day"], row["end"]) for row in rows) == calendar, "Календарь проб")
        counts = {
            "choice": 0,
            "all_status": dict.fromkeys(STATUSES, 0),
            "choice_status": dict.fromkeys(STATUSES, 0),
            **dict.fromkeys((*FROZEN, "frozen_any"), 0),
        }
        for row, checks in zip(rows, frozen, strict=True):
            feed.require((row["rho_pct"], row["slip_bp"]) == (0, bp), "Условия исполнения")
            current = checks if bp == 0 else _checks(row)
            feed.require(not any(_breaches(current, 0)), "Выполнимость пересчитанного C")
            status = row["status"]
            feed.require(status in STATUSES, "Статус совместимости")
            counts["all_status"][status] += 1
            if row["choice"]:
                counts["choice"] += 1
                counts["choice_status"][status] += 1
            flags = _breaches(checks, bp)
            for name, flag in zip(FROZEN, flags, strict=True):
                counts[name] += int(flag)
            counts["frozen_any"] += int(any(flags))
        result[str(bp)] = counts
    return result
