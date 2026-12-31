"""Вклады исходных месяцев в интегральную разность годовых ES"""

from math import fsum, isfinite


ANCHORS = ("equal", "candidate", "control", "midpoint")
CHECK = 1e-10


def decompose(case):
    """Месячные вклады после переноса на ES, суммы и признак устойчивости"""
    parts = {(anchor, key): [] for anchor in ANCHORS for key in ("exposure", "selection")}
    parts["fees"] = []
    for month, k in zip(case["months"], case["k"], strict=True):
        a, b, returns = month["a"], month["b"], month["r"]
        if not isfinite(k) or k < 0:
            raise ValueError("Недопустимый коэффициент переноса")
        holdings = tuple(zip(a, b, returns, strict=True))
        q_x, q_y = fsum(a), fsum(b)
        m = month["m"]
        r_x = fsum(x * r for x, _, r in holdings) / q_x if q_x else m
        r_y = fsum(y * r for _, y, r in holdings) / q_y if q_y else m
        rates = (m, r_x, r_y, fsum((r_x, r_y)) / 2)
        commission = month["fx"] - month["fy"]
        multiplier_gap = month["gy"] - month["gx"]
        parts["fees"].append(k * commission)
        for anchor, rate in zip(ANCHORS, rates, strict=True):
            common = (q_y - q_x) * rate
            selection = fsum((y - x) * (r - rate) for x, y, r in holdings)
            if not abs(fsum((common, selection, commission)) - multiplier_gap) <= CHECK:
                raise ValueError("Месячное разложение расходится с множителями")
            parts[anchor, "exposure"].append(k * common)
            parts[anchor, "selection"].append(k * selection)
    if not parts["fees"]:
        raise ValueError("Нет полных месяцев")
    values = {key: fsum(row) for key, row in parts.items()}
    fees = values["fees"]
    stable = all(
        values[anchor, "selection"] > max(abs(values[anchor, "exposure"]), abs(fees))
        for anchor in ANCHORS
    )
    return parts, values, stable


def components(case):
    """Интерфейс общей сборки по равновесному ориентиру"""
    _, values, stable = decompose(case)
    return dict(exposure=values["equal", "exposure"], selection=values["equal", "selection"],
                fees=values["fees"], stable=stable)
