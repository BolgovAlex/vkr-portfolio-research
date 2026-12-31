"""Сертификат пяти текущих пакетов по прогнозам H и B"""

from math import fsum, isfinite, log1p
from r136 import feed


def ratios(s, scenarios, start, change):
    """Относительная разность множителей двух концов, до округления смеси"""
    y, z = s["y"], s["z"]
    delta = [v-u for u,v in zip(y,z,strict=True)]
    q = []
    for r in scenarios:
        base = fsum((1., -start, *(w*a for w,a in zip(y,r,strict=True))))
        diff = fsum((-change, *(d*a for d,a in zip(delta,r,strict=True))))
        if not (base > 0 and base+diff > 0):
            raise ValueError("NONPOSITIVE")
        q.append(diff / base)
    if not q:
        raise ValueError("EMPTY_MODEL")
    return q


def loss(q, d, share):
    if share == 0:
        return max(0., d)
    if share == 1:
        return max(0., -d)
    # Отношение лучшего конца к пакету в каждом сценарии, затем среднее логарифмов
    offset = float(d > 0) - share
    return fsum(log1p(offset*v/(1+share*v)) for v in q)/len(q)


def certificate(s):
    """Максимум по двум моделям. Лучшая из двух конечных сделок зависит от модели"""
    if not s["ready"] or tuple(s["y"]) == tuple(s["z"]):
        return {name: {"bound": 0.0, "regret": 0.0} for name in feed.RULES}
    h, b = float(s["dh"]), float(s["db"])
    if not (isfinite(h) and isfinite(b)):
        raise ValueError("NONFINITE_GAP")
    p, n = max(0., h, b), max(0., -h, -b)
    ty, tz = (feed.turnover(s["c"], s["e"], s[k]) for k in ("y","z"))
    models = [(ratios(s, s[k], s["t"]*ty, s["t"]*(tz-ty)), d)
              for k, d in (("H", h), ("B", b))]
    result = {}
    for name in feed.RULES:
        share = float(s["lambdas"][name])
        turnover = feed.turnover(s["c"], s["e"], s["weights"][name])
        if not 0 <= share <= 1 or abs(turnover - (ty + share*(tz-ty))) > feed.TOL:
            raise ValueError("SEGMENT")
        worst = max(loss(q,d,share) for q,d in models)
        bound = max((1.-share)*p, share*n)
        if not isfinite(worst) or worst > bound + feed.TOL:
            raise ValueError("CERTIFICATE")
        result[name] = {"bound": bound, "regret": worst}
    return result
