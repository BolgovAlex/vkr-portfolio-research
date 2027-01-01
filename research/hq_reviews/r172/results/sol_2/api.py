"""Атрибуция сохраненных целей и фильтр сводных величин"""

from itertools import product
from math import fsum

import numpy as np

from r172 import feed
from r172.results.sol_2.account import FIELDS, RATE, check_open, close


_COMPONENTS = FIELDS[:3]
_BASIS = dict(zip(FIELDS, ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1)), strict=True))


def _forms(series, fields):
    """Помесячные ряды для восстановимых сумм со знаками, начиная с нуля"""
    basis = tuple(_BASIS[key] for key in fields)
    vectors = {}
    # Нулевой набор идет первым. Равные сочетания дают одно и то же тождество
    for signs in product((0, -1, 1), repeat=len(basis)):
        coeff = tuple(sum(sign * v[i] for sign, v in zip(signs, basis, strict=True))
                      for i in range(3))
        if coeff not in vectors:
            vectors[coeff] = signs
    inputs = np.array([series[key] for key in fields]).reshape(len(fields), len(series["total"]))
    return np.array(tuple(vectors.values())) @ inputs


def _safe(series, fields):
    left, middle, right = (_forms(series[key], fields[key]) for key in feed.PAIRS)
    controls = middle[:, None, :] + right[None, :, :]
    for i, v in enumerate(left):
        support = np.count_nonzero(np.abs(controls + v) > feed.EPS, axis=-1)
        if i == 0:
            support[0, 0] = 5  # Тождество 0 = 0
        if support.min() < 5:
            return False
    return True


def _public(series):
    support = {
        pair: {key: feed.support(values) for key, values in fields.items()}
        for pair, fields in series.items()
    }
    selected = {pair: () for pair in feed.PAIRS}
    for key in ("total", *_COMPONENTS):
        for pair in feed.PAIRS:
            if support[pair][key] < 5:
                continue
            trial = dict(selected)
            trial[pair] += (key,)
            if _safe(series, trial):
                selected = trial
    return {
        pair: {
            key: round(10000 * fsum(series[pair][key]) / len(series[pair][key]), 6)
            if key in selected[pair] else None
            for key in FIELDS
        }
        for pair in feed.PAIRS
    }


def attribution(rows):
    rows = tuple(rows)
    feed.require(
        len(rows) == 270 and len({row["day"][:7] for row in rows}) == 270 and RATE == feed.F,
        "Календарь или ставка",
    )
    public = {key: feed.counts(rows, key) for key in feed.PAIRS}
    series = {pair: {key: [] for key in FIELDS} for pair in feed.PAIRS}
    for pair in feed.PAIRS:
        balance_ok = 0
        for row in rows:
            plan = row["pairs"][pair]
            check_open(plan)
            balance_ok += 1
            g, terms = close(plan, row["actual"])
            feed.require(g == plan["g"] and terms["total"] == plan["d"], "Сверка закрытия")
            for key, value in terms.items():
                series[pair][key].append(value)
        public[pair]["balance_ok"] = balance_ok
    for pair, metrics in _public(series).items():
        public[pair].update(metrics)
    return public
