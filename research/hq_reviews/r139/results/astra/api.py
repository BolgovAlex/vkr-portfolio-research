"""Необходимые условия допуска при сохранении позиций без цены"""

from fractions import Fraction

from r139.feed import ALL, ONE, SELL, V


def certificate(s):
    """Верхняя граница капитала и первое доказанное противоречие"""
    k, w, e = s["k"], s["w"], s["e"]
    flat = 1 - SELL * (e + sum(k))
    # Из R + X <= ALL * (flat + SELL * R) для удержанной стоимости R
    room = max(Fraction(0), (ALL * flat - s["X"]) / (1 - ALL * SELL))
    ceiling = min(1 - SELL * e, flat + SELL * room)

    # Целые старые акции, которые в принципе можно сохранить под обоими лимитами
    kept = Fraction(0)
    for i in s["known"]:
        lot = s["prices"][i] / V
        kept += lot * (min(k[i], w[i], ONE * ceiling) // lot)
    upper = min(ceiling, flat + SELL * kept)

    reason = None
    if any(s["c"][i] > w[i] for i in s["held"]):
        reason = "FROZEN_TARGET"
    elif s["X"] > ALL * upper:
        reason = "FROZEN_TOTAL"
    elif s["m"] > ONE * upper:
        reason = "FROZEN_SINGLE"
    return dict(upper_nav=upper, impossible=reason is not None, reason=reason)
