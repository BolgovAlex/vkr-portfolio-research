"""Денежный порог плана на общем входящем счете M"""

from math import fsum, isfinite

FEE = 0.0003


def liquidity(row, arm, allow_exit):
    """Вернуть суммы в долях входящего счета и минимальную долю выручки"""
    if arm not in ("H", "B", "M") or type(allow_exit) is not bool:
        raise ValueError("LIQUIDITY_ARGUMENT")
    current = row["c"]
    target = row["points"][arm]["x"]
    exit_value = row["e"]
    if not all(isfinite(v) and v >= 0 for v in (*current, *target, exit_value)):
        raise ValueError("POSITIONS")
    initial = 1.0 - fsum((*current, exit_value))
    if initial < 0:
        raise ValueError("OPENING_CASH")

    changes = tuple(new - old for old, new in zip(current, target, strict=True))
    buys = fsum(change for change in changes if change > 0)
    sales = fsum(-change for change in changes if change < 0)
    eligible_sales = fsum((sales, exit_value)) if allow_exit else sales
    required = (1.0 + FEE) * buys
    proceeds = (1.0 - FEE) * eligible_sales
    gap = required - initial
    if gap <= 0:
        fraction = 0.0
    elif gap > proceeds:
        fraction = None
    else:
        fraction = gap / proceeds
    return dict(initial=initial, required=required, proceeds=proceeds, fraction=fraction)
