"""Проверка опоры новых величин вместе с базами из прежних сводок"""

from fractions import Fraction
from itertools import combinations

import numpy as np

from r147 import feed
from r147.results.sol_4.analysis import EPS, fixed_loss
from r147.results.sol_4.api import SLIP_BP

METRICS = (
    "extra", "extra_change", "buys_gap", "sells_gap", "cost_gap", "D2_gap",
    "frozen_cost_loss", "frozen_exit_loss",
)
MIN_SUPPORT = 5
RANK_TOL = 1e-9


def _support(series):
    return sum(abs(v) > EPS for v in series)


def _column(series):
    v = np.asarray(series, dtype=float)
    scale = np.linalg.norm(v)
    return v / scale if scale else v


def _rank(matrix):
    return int(np.count_nonzero(np.linalg.svd(matrix, compute_uv=False) > RANK_TOL))


class Disclosure:
    """Сохранить ранг на четырех из восьми последовательных групп"""

    def __init__(self, anchors):
        unique = tuple(dict.fromkeys(anchors))
        self.known = [v for v in unique if _support(v) >= MIN_SUPPORT]
        self.matrix = np.column_stack([_column(v) for v in self.known])
        blocks = np.array_split(np.arange(len(unique[0])), 8)
        self.subsets = [np.concatenate(ix) for ix in combinations(blocks, 4)]
        self.gaps = self._gaps(self.matrix)

    def _gaps(self, matrix):
        full = _rank(matrix)
        return tuple(full - _rank(matrix[ix]) for ix in self.subsets)

    def expose(self, values, n):
        support = _support(values)
        result = {"mean_pp": None, "support": support, "status": "LOW_SUPPORT"}
        if support < MIN_SUPPORT:
            return result
        for other in self.known:
            for sign in (-1, 1):
                count = _support(tuple(a + sign * b for a, b in zip(values, other, strict=True)))
                if 0 < count < MIN_SUPPORT:
                    return result | {"status": "DIFFERENCE_WITHHELD"}

        updated = np.column_stack((self.matrix, _column(values)))
        gaps = self._gaps(updated)
        if any(a > b for a, b in zip(gaps, self.gaps, strict=True)):
            return result | {"status": "DIFFERENCE_WITHHELD"}
        self.matrix, self.gaps = updated, gaps
        self.known.append(values)
        return result | {"mean_pp": round(float(100 * sum(values, feed.ZERO) / n), 8), "status": "OK"}


def _stock(plan):
    return feed.ZERO if plan is None else plan["stock"]


def _earlier(case):
    """Опора R145/R146 и базовые разности R147 без фактических исходов"""
    row, new = case["row"], case["new"]
    target = max(row["due"], row["remaining"])
    wipe_3, wipe_0, wipe_100 = (
        feed.accounts.protect(row, target, fee, slip)["plan"] for fee, slip in ((3, 0), (10, 0), (10, SLIP_BP))
    )
    raw = sum(row["x"], feed.ZERO)
    values = {"raw": raw, "cap": sum(row["a"], feed.ZERO)}
    for key, plan in (("wipe3", wipe_3), ("wipe0", wipe_0), ("wipe100", wipe_100),
                      ("ray0", row["ray"]), ("ray100", new["ray"]), ("clip0", row["clip"])):
        if plan is not None:
            values[key] = _stock(plan)
    if wipe_3 is not None:
        for slip, plan in ((0, wipe_0), (SLIP_BP, wipe_100)):
            if plan is not None:
                values[f"R145_cut_{slip}"] = _stock(wipe_3) - _stock(plan)
    if row["ray"] is not None:
        clip, ray = row["clip"], row["ray"]
        values.update(
            extra0=clip["stock"] - ray["stock"], cost0=clip["cost"] - ray["cost"],
            buys0=clip["buys"] - ray["buys"], sells0=clip["sells"] - ray["sells"],
        )
        values.update({f"ray_fixed_{k}": v for k, v in fixed_loss(ray, case["fixed"]["ray"]).items()})
    return values


def _anchors(books, include, dates):
    n_months = len(include)
    anchors = [(feed.ONE,) * n_months, tuple(feed.ONE if ok else feed.ZERO for ok in include)]
    for cases in books.values():
        old = [_earlier(c) for c in cases]
        for key in sorted({k for row in old for k in row}):
            values = tuple(r.get(key, feed.ZERO) for r in old)
            anchors.append(values)
            anchors.append(tuple(v if ok else feed.ZERO for v, ok in zip(values, include, strict=True)))
            n = sum(key in row for row in old)
            if n and n != dates:
                anchors.append(tuple(v * Fraction(dates, n) for v in values))
    return anchors


def release(books):
    include = tuple(
        all(c["effects"] is not None and c["row"]["ready"] for c in group)
        for group in zip(*(books[b] for b in feed.BOOKS), strict=True)
    )
    dates = sum(include)
    guard = Disclosure(_anchors(books, include, dates))
    rows = []
    for metric in METRICS:
        for book, cases in books.items():
            values = tuple(
                c["effects"][metric] if ok else feed.ZERO for c, ok in zip(cases, include, strict=True)
            )
            rows.append({"book": book, "metric": metric, "active_months": dates, **guard.expose(values, dates)})
    return rows
