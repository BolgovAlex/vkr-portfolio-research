"""Проверка опоры публикуемых сумм и их разностей"""

from fractions import Fraction
from math import fsum

from r142.results.sol_4.api import DIRECTION, PRESENCE

MIN_SUPPORT = 5
METRICS = (*DIRECTION, *PRESENCE, *(g + "_abs" for g in PRESENCE))


def _basis_rows(rows, excluded=frozenset()):
    basis = []
    chosen = set()
    for i, row in enumerate(rows):
        if i in excluded:
            continue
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


def _small_hit(bases, limit):
    """Набор не более limit месяцев, пересекающий каждый уже найденный базис"""
    if not bases:
        return frozenset()
    if limit:
        for i in sorted(bases[0]):
            other = tuple(basis for basis in bases if i not in basis)
            found = _small_hit(other, limit - 1)
            if found is not None:
                return found | {i}
    return None


def supported_span(columns):
    """Ненулевая комбинация столбцов пары не сосредоточена в 1-4 месяцах"""
    rows = [r for r in zip(*columns, strict=True) if any(r)]
    basis = _basis_rows(rows)
    rank = len(basis)
    if not rank:
        return True
    bases = [basis]
    excluded = set(basis)
    for _ in range(1, MIN_SUPPORT):
        basis = _basis_rows(rows, excluded)
        if len(basis) != rank:
            break
        bases.append(basis)
        excluded.update(basis)
    else:
        return True

    # Если малое множество встречает все базисы, ищем базис вне него
    while (hit := _small_hit(tuple(bases), MIN_SUPPORT - 1)) is not None:
        basis = _basis_rows(rows, hit)
        if len(basis) != rank:
            return False
        bases.append(basis)
    return True


def _supported_difference(vector, reference, direction):
    count = sum(x + direction * y != 0 for x, y in zip(vector, reference, strict=True))
    return count == 0 or count >= MIN_SUPPORT


def _cross_pair_safe(pair, metric, vector, visible):
    for (other, _), other_vector in visible.items():
        if other != pair and any(
            not _supported_difference(vector, other_vector, direction) for direction in (-1, 1)
        ):
            return False
    orientation = {"B-H": 1, "H-M": 1, "B-M": -1}
    if pair not in orientation:
        return True
    others = [(p, sign) for p, sign in orientation.items() if p != pair]
    if all((p, metric) in visible for p, _ in others):
        (p, r), (q, s) = others
        residual = tuple(
            r * x + s * y for x, y in zip(visible[p, metric], visible[q, metric], strict=True)
        )
        return _supported_difference(vector, residual, orientation[pair])
    return True


def release_totals(cases):
    # Общий итог состава может появиться в выдаче другой роли
    columns = {pair: [series["total"]] for pair, series in cases.items()}
    visible = {(pair, "total"): series["total"] for pair, series in cases.items()}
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
            elif not supported_span([*columns[pair], vector]) or not _cross_pair_safe(
                pair, metric, vector, visible
            ):
                status = "DIFFERENCE_WITHHELD"
            else:
                status = "OK"
                pp = round(total * 100, 6) or 0.0
                columns[pair].append(vector)
                visible[pair, metric] = vector
            rows.append({
                "pair": pair, "metric": metric, "support_months": support,
                "sign": sign, "status": status, "pp": pp,
            })
    return rows
