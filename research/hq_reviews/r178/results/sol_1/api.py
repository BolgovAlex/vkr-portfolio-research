"""Исключение непрерывных календарных блоков из разности роста R133"""

from fractions import Fraction

from r178 import feed


def _point(years, months, ratio):
    return {
        "k": len(years),
        "years": years,
        "months": months,
        "ratio": feed.exact(ratio),
        "bp": feed.log_bp(ratio),
    }


def blocks(series):
    """Вернуть худший остаток для каждого числа исключенных полных лет"""
    periods = tuple(series)
    feed.require(periods, "Пустой период")
    years = [period.year for period in periods]
    months = [period.months for period in periods]
    feed.require(
        all(right == left + 1 for left, right in zip(years, years[1:])),
        "Разрыв или повтор года",
    )
    feed.require(
        all(n == 12 for n in months[:-1]) and 0 < months[-1] <= 12,
        "Неполный календарный блок",
    )

    prefix = [Fraction(1)]
    for period in periods:
        try:
            ratio = period.ratio
        except ZeroDivisionError as error:
            raise ValueError("Нулевой множитель") from error
        feed.require(isinstance(ratio, (Fraction, int)) and ratio > 0, "Отношение")
        prefix.append(prefix[-1] * ratio)

    base = prefix[-1]
    direction = feed.sign(base)
    total_months = sum(months)
    result = {
        "base": feed.exact(base),
        "sign": direction,
        "loss_k": None,
        "reverse_k": None,
        "frontier": [_point([], total_months, base)],
        "single_loss": [],
        "single_reverse": [],
    }
    if direction == 0:
        return result

    full_years = len(periods) - (months[-1] < 12)
    max_k = min(full_years, (total_months - 1) // 12)
    worst_remaining = min if direction > 0 else max
    for k in range(1, max_k + 1):
        remaining = [
            base * prefix[start] / prefix[start + k]
            for start in range(full_years - k + 1)
        ]
        worst = worst_remaining(remaining)
        start = remaining.index(worst)
        result["frontier"].append(
            _point(years[start : start + k], total_months - 12 * k, worst)
        )
        worst_sign = feed.sign(worst)
        if result["loss_k"] is None and worst_sign != direction:
            result["loss_k"] = k
        if result["reverse_k"] is None and worst_sign == -direction:
            result["reverse_k"] = k
        if k == 1:
            for year, ratio in zip(years[:full_years], remaining, strict=True):
                sign = feed.sign(ratio)
                if sign != direction:
                    result["single_loss"].append(year)
                if sign == -direction:
                    result["single_reverse"].append(year)
    return result


def study():
    return {
        "cases": [
            {"pair": pair, "horizon": horizon, "result": blocks(series)}
            for pair, horizon, series in feed.cases()
        ]
    }
