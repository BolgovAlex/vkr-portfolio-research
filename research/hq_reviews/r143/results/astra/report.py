"""Порог и защита средних, включая разности с соседними оценками"""

from math import fsum

from r143 import feed
from r143.results.astra.api import _gain


def decision(values):
    if values["upper"] < feed.DELTA:
        return "EXCLUDED"
    if values["endpoint"] >= feed.DELTA:
        return "REACHED_AT_ENDPOINT"
    return "UNKNOWN"


def support(values):
    return sum(abs(x) > feed.EPS for x in values)


def safe(columns, public):
    # Две записи одной границы проверяем по отдельности, публикуем одно число
    for series in columns:
        if support(series) < 5:
            return False
        for other in public:
            for sign in (-1, 1):
                diff = [u + sign * v for u, v in zip(series, other, strict=True)]
                if support(diff) < 5 and any(diff):
                    return False
    return True


def nearby(rows):
    # Вклады в контрасты общего плана используются здесь только для проверки публикации
    pairs = (("hist", "base"), ("full", "base"), ("hist", "equal"),
             ("equal", "base"), ("dust_hist", "dust_equal"), ("dust_hist", "base"))
    return [[_gain(r["g"][a], r["g"][b]) for r in rows] for a, b in pairs]


def upper_terms(values, terms):
    lo, hi, end = (values[key] for key in ("tangent0", "tangent1", "endpoint"))
    if lo <= 0:
        return [[0.0] * len(terms["endpoint"])]
    if hi >= 0:
        return [terms["endpoint"]]
    # Только разложение двух одинаковых высот для контроля раскрытия
    return [
        [d * ((end - hi) / (lo - hi)) for d in terms["tangent0"]],
        [g + d * ((end - lo) / (lo - hi))
         for g, d in zip(terms["endpoint"], terms["tangent1"], strict=True)],
    ]


def public_bounds(rows, calculations):
    prior = nearby(rows)
    out = []
    for arm, (values, terms) in calculations.items():
        d0, d1 = values["tangent0"], values["tangent1"]
        method = "BASE" if d0 <= 0 else "ENDPOINT" if d1 >= 0 else "INTERSECTION"
        row: dict = dict(arm=arm, months=len(rows), bound_case=method,
                   first_excludes=int(max(0, d0) < feed.DELTA), decision=decision(values))
        for key in ("endpoint", "upper", "tangent0", "tangent1"):
            columns = upper_terms(values, terms) if key == "upper" else [terms[key]]
            feed.require(all(abs(fsum(v) / len(v) - values[key]) <= feed.EPS for v in columns),
                         "Вклады в границу")
            shown = safe(columns, prior)
            row[key + "_support"] = min(map(support, columns))
            row[key + "_status"] = "OK" if shown else "SUPPRESSED"
            row[key + "_log_bp"] = round(10000 * values[key], 7) if shown else None
            if shown:
                prior.extend(columns)
        out.append(row)
    return out


def section(data):
    return """### Можно ли достичь порога изменения логарифмического роста

Сравниваем разовые замены при неизменном исходном состоянии B"""
