"""Точные границы номинальной потери при первом размещении E"""

from fractions import Fraction as F
from math import ceil, floor


BASIS_POINTS = 10_000
TOLERANCES = (1, 5, 10, 25)
FEE = F(3, BASIS_POINTS)
ACTIVE_COUNT = 16
STOCK_FRACTION = F(4, 5)
START_CAPITAL_RATIO = 1 / (1 + FEE * STOCK_FRACTION)
START_ISSUE_RATIO = STOCK_FRACTION * START_CAPITAL_RATIO / ACTIVE_COUNT


def exact_threshold(price_cents: int, bps: int) -> int:
    """Первый целый цент капитала, после которого потеря всегда строго ниже bps"""
    if type(price_cents) is not int or price_cents <= 0 or type(bps) is not int or bps not in TOLERANCES:
        raise ValueError("ожидаются положительная цена в центах и допустимый порог")
    a, tolerance = START_ISSUE_RATIO, F(bps, BASIS_POINTS)
    last_band = ceil(a / tolerance) - 1
    lot_capital = price_cents / a
    edge = last_band * lot_capital
    last_cent = ceil(edge) - 1
    distance = edge - last_cent
    width = edge - (last_band - 1) * price_cents / (a - tolerance)
    if distance > width:
        # Пока дробная часть не пересекла ноль, расстояние и ширина меняются линейно
        whole_step = floor(lot_capital)
        fraction_step = lot_capital - whole_step
        width_step = price_cents / (a - tolerance) - lot_capital
        steps = ceil((distance - width) / (fraction_step + width_step))
        last_cent -= steps * whole_step
    return last_cent + 1


def sufficient_threshold(total_prices_cents: int, bps: int) -> int:
    """Гарантия по сумме стоимостей одной акции каждого зависимого выпуска"""
    return ceil(F(total_prices_cents * BASIS_POINTS, bps))


def rounding_loss(capital_cents: int, price_cents: int) -> F:
    """Неразмещенный номинал в центах на искусственной отметке"""
    target = START_ISSUE_RATIO * capital_cents
    return target - price_cents * floor(target / price_cents)


def panel_bounds(groups):
    by_issue, by_signal = [], []
    for signal, entries in groups.items():
        prices = [price for _, price in entries]
        for bps in TOLERANCES:
            exacts = {}
            for sid, price in entries:
                exact = exact_threshold(price, bps)
                sufficient = sufficient_threshold(price, bps)
                exacts[sid] = exact
                by_issue.append(dict(signal=signal, security_id=sid, price_cents=price, bps=bps,
                                     exact_min_capital_cents=exact, last_violating_capital_cents=exact - 1,
                                     one_lot_sufficient_cents=sufficient, one_lot_excess_cents=sufficient - exact))
            witness = min(exacts, key=lambda sid: (-exacts[sid], sid))
            any_issue = exacts[witness]
            largest_price = max(prices)
            by_signal.append(dict(
                signal=signal, bps=bps, issue_count=len(entries), largest_price_cents=largest_price,
                witness_security_id=witness, any_issue_exact_min_capital_cents=any_issue,
                any_issue_one_lot_sufficient_cents=sufficient_threshold(largest_price, bps),
                sum_prices_cents=sum(prices), sum_sufficient_min_capital_cents=sufficient_threshold(sum(prices), bps),
            ))
    return by_issue, by_signal
