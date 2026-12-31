"""Проверка опоры публикуемых сумм и их разностей"""

from fractions import Fraction
from math import fsum

from r142.results.sol_4.api import DIRECTION, PRESENCE

MIN_SUPPORT = 5
METRICS = (*DIRECTION, *PRESENCE, *(g + "_abs" for g in PRESENCE))


def _basis_rows(rows):
    basis = []
    chosen = set()
    for i, row in enumerate(rows):
        v = list(row)
        for pivot, direction in basis:
            factor = v[pivot]
            if factor:
                v = [x - factor * y for x, y in zip(v, direction, strict=True)]
        for j, scale in enumerate(v):
            if scale:
                basis.append((j, tuple(Fraction(x) / scale for x in v)))
                chosen.add(i)
                break
        if len(basis) == len(row):
            break
    return chosen


def supported_span(columns):
    """Пять раздельных наборов месяцев с полным рангом опубликованных столбцов"""
    rows = [r for r in zip(*columns, strict=True) if any(r)]
    basis = _basis_rows(rows)
    rank = len(basis)
    # Любая ненулевая разность видна в каждом наборе полного ранга
    for _ in range(1, MIN_SUPPORT):
        rows = [r for i, r in enumerate(rows) if i not in basis]
        basis = _basis_rows(rows)
        if len(basis) != rank:
            return False
    return True


def release_totals(cases):
    # Общий итог состава может появиться в выдаче другой роли
    columns = [series["total"] for series in cases.values()]
    rows = []
    for pair, series in cases.items():
        for metric in METRICS:
            vector = series[metric]
            support = sum(v != 0 for v in vector)
            total = fsum(vector)
            sign = (total > 0) - (total < 0)
            pp = None
            if support < MIN_SUPPORT:
                status = "LOW_SUPPORT"
            elif not supported_span([*columns, vector]):
                status = "DIFFERENCE_WITHHELD"
            else:
                status = "OK"
                pp = total * 100
                columns.append(vector)
            rows.append({
                "pair": pair, "metric": metric, "support_months": support,
                "sign": sign, "status": status, "pp": pp,
            })
    return rows
