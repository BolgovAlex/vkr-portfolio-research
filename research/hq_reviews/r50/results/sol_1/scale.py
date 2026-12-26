"""Дневные метрики и точное сравнение с риском и оборотом Марковица"""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from .inputs import MODELS, SCOPE


ZERO = Fraction(0)
ONE = Fraction(1)
ROUND6 = Decimal("0.000001")
PERIODS = {"WHOLE": (0, 40), "JAN": (0, 21), "FEB": (21, 40)}


@dataclass(frozen=True)
class Drawdown:
    size: Fraction
    peak: int
    trough: int
    recovery: int | None


def normalize(values):
    return tuple(Fraction(value, values[0]) for value in values)


def drawdown(values):
    high = peak = trough = 0
    deepest = ZERO
    for i, current in enumerate(values):
        if current > values[high]:
            high = i
        fall = 1 - current / values[high]
        if fall > deepest:
            deepest, peak, trough = fall, high, i
    recovery = next((i for i in range(trough + 1, len(values)) if values[i] >= values[peak]), None) if deepest else None
    return Drawdown(deepest, peak, trough, recovery)


def variance(values):
    returns = [right / left - 1 for left, right in zip(values, values[1:])]
    n = len(returns)
    if n < 2:
        return None
    mean = sum(returns) / n
    return sum((daily - mean) ** 2 for daily in returns) / (n - 1)


def decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def volatility_pct(sample_variance):
    if sample_variance is None:
        return None
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        return (decimal(sample_variance).sqrt() * 100).quantize(ROUND6)


def logarithm(ratio, multiplier=1):
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        return (decimal(ratio).ln() * multiplier).quantize(ROUND6)


def drawdown_cap(values, ceiling):
    """Минимум точных ограничений по всем датированным парам"""
    cap, witness = ONE, None
    for j, later in enumerate(values):
        for i in range(j):
            earlier = values[i]
            coeff = earlier - later - ceiling * (earlier - 1)
            if coeff > 0:
                upper = ceiling / coeff
                if upper < cap or (upper == cap and witness is None):
                    cap, witness = upper, (i, j)
    return cap, witness


def turnover_cap(model_turnover, markowitz_turnover):
    return min(ONE, markowitz_turnover / model_turnover) if model_turnover else ONE


def combined(values, share):
    return tuple(1 + share * (value - 1) for value in values)


def strict_interval(slope, target, cap):
    """Доли из [0, cap], на которых slope * доля строго выше target"""
    first, last = ZERO > target, slope * cap > target
    if first and last:
        return f"[0,{cap}]"
    if not (first or last):
        return "EMPTY"
    cross = target / slope
    return f"[0,{cross})" if first else f"({cross},{cap}]"


def build_scaling(dates, levels, trades):
    rows, intervals = [], []
    for period, (a, b) in PERIODS.items():
        days = dates[a:b + 1]
        paths = {model: normalize(tuple(row.nav for row in levels[model][a:b + 1])) for model in MODELS}
        turnover = {}
        trade_days = {}
        for model in MODELS:
            fills = [deal for deal in trades[model] if days[0] < deal.execution <= days[-1]]
            turnover[model] = Fraction(sum(deal.notional for deal in fills), levels[model][a].nav)
            trade_days[model] = " ".join(sorted({deal.execution for deal in fills}))
        mark = paths["M"]
        m_growth, m_drawdown, m_turnover = mark[-1] - 1, drawdown(mark), turnover["M"]
        m_vol = volatility_pct(variance(mark))

        for model in ("H", "B"):
            raw, model_turnover = paths[model], turnover[model]
            raw_growth = raw[-1] - 1
            risk_cap, witness = drawdown_cap(raw, m_drawdown.size)
            volume_cap = turnover_cap(model_turnover, m_turnover)
            share = min(risk_cap, volume_cap)
            path = combined(raw, share)
            joint_growth = path[-1] - 1
            joint_drawdown = drawdown(path)
            joint_variance = variance(path)
            binding = [name for name, active in (
                ("DRAWDOWN", share == risk_cap and witness is not None),
                ("TURNOVER", share == volume_cap and bool(model_turnover) and share * model_turnover == m_turnover),
                ("SHARE_CAP", share == 1),
            ) if active]
            key = dict(scope=SCOPE, period=period, model=model, start=days[0], end=days[-1])
            rows.append(dict(
                **key, m_growth=m_growth, m_drawdown=m_drawdown.size,
                m_peak=days[m_drawdown.peak], m_trough=days[m_drawdown.trough], m_recovery=(
                    days[m_drawdown.recovery] if m_drawdown.recovery is not None else None),
                m_turnover=m_turnover, m_daily_vol_pct=m_vol,
                raw_growth=raw_growth, raw_drawdown=drawdown(raw).size, raw_turnover=model_turnover,
                drawdown_cap=risk_cap, drawdown_cap_peak=days[witness[0]] if witness else None,
                drawdown_cap_trough=days[witness[1]] if witness else None,
                turnover_cap=volume_cap, trade_dates=trade_days[model], m_trade_dates=trade_days["M"],
                joint_cap=share, joint_binding=" ".join(binding), growth_at_joint=joint_growth,
                log_growth_at_joint=logarithm(path[-1]), log_excess_vs_m_bp_at_joint=logarithm(path[-1] / mark[-1], 10_000),
                drawdown_at_joint=joint_drawdown.size, peak_at_joint=days[joint_drawdown.peak],
                trough_at_joint=days[joint_drawdown.trough], recovery_at_joint=(
                    days[joint_drawdown.recovery] if joint_drawdown.recovery is not None else None),
                turnover_at_joint=share * model_turnover, daily_variance_at_joint=joint_variance,
                daily_vol_pct_at_joint=volatility_pct(joint_variance),
            ))
            intervals.append(dict(
                **key, admissible=f"[0,{share}]", raw_growth=raw_growth, m_growth=m_growth,
                strictly_above_m=strict_interval(raw_growth, m_growth, share),
                strictly_above_cash=strict_interval(raw_growth, ZERO, share),
                strictly_above_both=strict_interval(raw_growth, max(m_growth, ZERO), share),
                raw_excess_vs_m=raw_growth - m_growth, excess_vs_m_at_joint=joint_growth - m_growth,
                cash_excess_vs_m=-m_growth, book_growth_at_joint=joint_growth,
                cash_component_at_joint=(1 - share) * (-m_growth),
                book_component_at_joint=share * (raw_growth - m_growth),
            ))
    return rows, intervals
