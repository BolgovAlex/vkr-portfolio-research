"""Переход R131 для счета в долях"""

from math import fsum, isclose, isfinite


FEE = 0.0003
LIMIT_TOL = 1e-10


def _number(value, label):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{label} должно быть конечным числом")
    try:
        result = float(value)
    except OverflowError:
        raise ValueError(f"{label} должно быть конечным числом") from None
    if not isfinite(result):
        raise ValueError(f"{label} должно быть конечным числом")
    return result


def _valid_key(value):
    return isinstance(value, str) and bool(value)


def align(job, positions):
    """Связать прежние доли и отдельно посчитать долю полных выходов"""
    if not isinstance(job, dict) or not isinstance(positions, dict):
        raise ValueError("Нужны состав и карта прежних долей")
    keys, links = job.get("keys"), job.get("links")
    if (
        not isinstance(keys, (list, tuple)) or not all(map(_valid_key, keys))
        or len(keys) != len(set(keys)) or (job.get("ready") is False and keys)
        or not isinstance(links, dict) or not links.keys() <= set(keys)
        or not all(map(_valid_key, links.values())) or len(links) != len(set(links.values()))
    ):
        raise ValueError("Структурный конфликт состава или связи")
    if not all(map(_valid_key, positions)):
        raise ValueError("Неверный ключ прежней позиции")
    prior = {key: _number(value, "Прежняя доля") for key, value in positions.items()}
    if any(value < 0 or value > 1 + LIMIT_TOL for value in prior.values()) or fsum(prior.values()) > 1 + LIMIT_TOL:
        raise ValueError("Недопустимые прежние доли")
    linked = set(links.values())
    return (tuple(prior.get(links.get(key), 0.0) for key in keys),
            fsum(value for key, value in prior.items() if key not in linked))


def _limits(x, c, e):
    if not isinstance(x, (tuple, list)) or len(x) != len(c):
        raise ValueError("Цели должны соответствовать порядку текущих ключей")
    goals = tuple(_number(value, "Цель") for value in x)
    if any(value < 0 or value > 0.1 + LIMIT_TOL for value in goals):
        raise ValueError("Недопустимая целевая доля")
    turnover = fsum((e, *(abs(goal - held) for goal, held in zip(goals, c))))
    fee = FEE * turnover
    assets = 1 - fee
    total_goal = fsum(goals)
    if assets <= 0 or total_goal > 0.8 * assets + LIMIT_TOL or any(
        goal > 0.1 * assets + LIMIT_TOL for goal in goals
    ):
        raise ValueError("Лимит долей после комиссии")
    return goals, turnover, fee, assets - total_goal


def advance(job, nav, positions, x, returns):
    """Провести месяц. Пропущенная доходность положительной цели получает FLAT"""
    c, e = align(job, positions)
    capital = _number(nav, "Входящий NAV")
    if capital <= 0:
        raise ValueError("Входящий NAV должен быть положительным")
    goals, turnover, fee, cash_fraction = _limits(x, c, e)
    if not isinstance(returns, (list, tuple)) or len(returns) != len(goals):
        raise ValueError("Исходы должны соответствовать порядку текущих ключей")
    observed = tuple(None if value is None else _number(value, "Доходность") for value in returns)
    if any(value is not None and value < -1 for value in observed):
        raise ValueError("Доходность ниже -1")
    missing_weight = fsum(goal for goal, value in zip(goals, observed) if value is None)
    changes = tuple(0.0 if value is None else value for value in observed)
    with_return = tuple(goal * (1 + value) for goal, value in zip(goals, changes))
    try:
        multiplier = fsum((1 - fee, *(goal * value for goal, value in zip(goals, changes))))
    except OverflowError:
        raise ValueError("Неконечный множитель счета") from None
    ending = capital * multiplier
    cash = capital * cash_fraction
    if not isfinite(ending) or not isfinite(multiplier) or ending <= 0 or cash < 0:
        raise ValueError("Недопустимый конечный NAV или касса")
    if not isclose(fsum((cash_fraction, *with_return)), multiplier, rel_tol=1e-12, abs_tol=1e-12):
        raise ValueError("Денежный баланс и изменение NAV расходятся")
    return {
        "nav": ending,
        "positions": {key: value / multiplier for key, value in zip(job["keys"], with_return)},
        "cash": cash, "turnover": turnover, "fee": fee,
        "missing_weight": missing_weight, "multiplier": multiplier,
    }
