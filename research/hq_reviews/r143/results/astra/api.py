"""Две касательные к среднему логарифмическому выигрышу относительно B"""

from math import fsum, isfinite, log1p


def _gain(alt, base):
    return log1p((alt - base) / base) if alt >= base else -log1p((base - alt) / alt)


def _terms(rows, arm):
    if arm not in ("hist", "full") or not rows:
        raise ValueError("Нужны непустая выборка и сравнение hist или full с base")
    start, end, gain = [], [], []
    for row in rows:
        base, alt = row["g"]["base"], row["g"][arm]
        if not (isfinite(base) and base > 0 and isfinite(alt) and alt > 0):
            raise ValueError("Нужны конечные положительные множители")
        change = alt - base
        start.append(change / base)
        end.append(change / alt)
        gain.append(_gain(alt, base))
    return dict(tangent0=start, tangent1=end, endpoint=gain)


def _envelope(d0, d1, gain):
    # Возвращаем высоту пересечения прямых, не выбирая параметр сделки
    if d0 <= 0:
        return 0.0
    if d1 >= 0:
        return gain
    return d0 * ((gain - d1) / (d0 - d1))


def _estimate(rows, arm):
    terms = _terms(rows, arm)
    values = {k: fsum(xs) / len(rows) for k, xs in terms.items()}
    values["upper"] = _envelope(values["tangent0"], values["tangent1"], values["endpoint"])
    return values, terms


def bound(rows, arm):
    """Производные, выигрыш на конце и верхняя граница в долях"""
    return _estimate(rows, arm)[0]
