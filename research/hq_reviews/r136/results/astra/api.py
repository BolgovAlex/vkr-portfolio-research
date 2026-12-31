"""Сертификат пяти текущих пакетов по прогнозам H и B"""

from math import isfinite
from r136 import feed


def certificate(s):
    """Потеря против лучшего конца в каждой модели, затем максимум по моделям"""
    if not s["ready"] or tuple(s["y"]) == tuple(s["z"]):
        return {name: {"bound": 0.0, "regret": 0.0} for name in feed.RULES}

    h, b = float(s["dh"]), float(s["db"])
    if not (isfinite(h) and isfinite(b)):
        raise ValueError("NONFINITE_GAP")
    p, n = max(0., h, b), max(0., -h, -b)
    result = {}
    for name in feed.RULES:
        share = float(s["lambdas"][name])
        # Из обеих оценок вычитается ожидаемый лог-рост y
        # gap заново считает оборот и комиссию именно переданного пакета
        probe = dict(s, z=s["weights"][name])
        worst = max(max(0., d) - feed.gap(probe, s[model])
                    for model, d in (("H", h), ("B", b)))
        bound = max((1. - share) * p, share * n)
        if not (0 <= share <= 1 and isfinite(worst) and worst <= bound + feed.TOL):
            raise ValueError("CERTIFICATE")
        result[name] = {"bound": bound, "regret": worst}
    return result
