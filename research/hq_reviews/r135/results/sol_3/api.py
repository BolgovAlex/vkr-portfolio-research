"""Денежный и весовой запас разового перевода при фиксированных отметках."""

from math import fsum, isfinite


FEE = 0.0003
ISSUER_CAP = 0.10
EQUITY_CAP = 0.80
MAX_STRESS = 0.01
MAX_MOVE = 0.01
TOL = 1e-10


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _weights(values, size=None):
    if values is None:
        return None
    values = tuple(values)
    _check(size is None or size == len(values), "WEIGHT_LENGTH")
    _check(all(x is None or (isfinite(x) and x >= -TOL) for x in values), "WEIGHT_VALUE")
    return None if None in values else tuple(map(float, values))


def _flows(target, current, exit_weight):
    changes = tuple(x - c for x, c in zip(target, current, strict=True))
    buy = fsum(max(v, 0.0) for v in changes)
    sell = fsum((exit_weight, *(max(-v, 0.0) for v in changes)))
    return buy, sell


def _cash(order, original, target, fee):
    current = _weights(order.get("c"), len(original) if original is not None else None)
    exit_weight = order.get("e")
    if current is None or original is None or exit_weight is None or fee is None:
        return None
    _check(isfinite(exit_weight) and exit_weight >= -TOL, "EXIT_WEIGHT")
    before = fsum((1.0, -fsum(current), -exit_weight))
    _check(before >= -TOL, "PRE_TRADE_CASH")
    buy, sell = _flows(original, current, exit_weight)
    turnover = fsum((buy, sell))
    saved_turnover = order.get("turnover")
    if saved_turnover is not None:
        _check(abs(turnover - saved_turnover) <= TOL, "TURNOVER")
    _check(abs(FEE * turnover - fee) <= TOL, "BASE_FEE")
    if target is not None:
        new_buy, new_sell = _flows(target, current, exit_weight)
        _check(abs(new_buy - buy) <= TOL and abs(new_sell - sell) <= TOL, "BUY_SELL")
    cash = fsum((before, sell, -buy, -fee))
    _check(cash >= -TOL, "POST_TRADE_CASH")
    _check(abs(cash - fsum((1.0, -fee, -fsum(original)))) <= TOL, "CASH_IDENTITY")
    return cash


def _exposure(target, fee):
    if target is None or fee is None:
        return None, None
    capital = 1.0 - fee
    issuer = ISSUER_CAP * capital - max(target, default=0.0)
    equity = EQUITY_CAP * capital - fsum(target)
    _check(min(issuer, equity) >= -TOL, "BASE_EXPOSURE")
    return issuer / ISSUER_CAP, equity / EQUITY_CAP


def _limit(headroom, slope):
    if headroom is None or slope == 0:
        return None
    return min(MAX_STRESS, max(0.0, headroom) / slope)


def _saving(row, original, target, moved):
    lost = row.get("lost")
    if lost is None:
        return None
    if moved == 0:
        return 0.0
    if original is None or target is None:
        return None
    actual = row.get("actual")
    terms = []
    for index, (x, y, flag) in enumerate(zip(original, target, lost, strict=True)):
        if x == y or flag == 0:
            continue
        if flag is None or actual is None or actual[index] is None:
            return None
        change = actual[index]
        _check(flag == 1 and isfinite(change) and change >= -1.0, "FUTURE_VALUE")
        terms.append((x - y) * (1.0 + change))
    return FEE * fsum(terms)


def _assessment(row, name):
    """Результат контракта и два необрезанных запаса для агрегатов."""
    order = row["order"]
    original = _weights(order["x"])
    target = _weights(row["weights"][name], len(original) if original is not None else None)
    move = None if name == "keep" else row["moves"][name]
    moved = 0.0
    if move is not None:
        i, j, d = move
        _check(i >= 0 and j >= 0 and i != j and 0 < d <= MAX_MOVE, "MOVE")
        moved = float(d)
    if original is not None and target is not None:
        directed = list(original)
        if move is not None:
            _check(i < len(directed) and j < len(directed), "MOVE_INDEX")
            directed[i] -= moved
            directed[j] += moved
        _check(all(abs(x - y) <= TOL for x, y in zip(directed, target, strict=True)), "MOVE_WEIGHTS")

    fee = order.get("fee")
    if fee is not None:
        _check(isfinite(fee) and 0 <= fee < 1, "FEE_VALUE")
        fee = float(fee)
    cash = _cash(order, original, target, fee)
    heads = _exposure(target, fee)
    exposure = min(heads) if heads[0] is not None else None
    slope = moved * (1.0 + FEE)
    saving = _saving(row, original, target, moved)
    return {
        "moved": moved,
        "cash": cash,
        "money_limit": _limit(cash, slope),
        "exposure_limit": _limit(exposure, slope),
        "future_saving": saving,
        "break_even": saving / slope if slope and saving is not None else None,
    }, heads


def buffer(row, name):
    """Ставки в долях цены, суммы в долях входящего счета H."""
    result, _ = _assessment(row, name)
    return result
