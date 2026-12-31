"""Поддержка и совместная безопасность средних вкладов"""

from math import fsum

import numpy as np

from r143 import feed
from r143.results.sol_2.api import CONTROLS
from r143.results.sol_2.study import ARMS, PUBLIC_LOGS


BP = 10_000
TABLES = ("effects", "losses")


def material(values):
    return sum(abs(v) > feed.EPS for v in values)


def mean(values):
    return fsum(values) / len(values) if values else None


def narrow_difference(vector):
    return 0 < material(vector) < 5


def broad(vector):
    if material(vector) < 5:
        return False
    order = np.sort(vector)
    span = np.searchsorted(order, order + 2 * feed.EPS, side="right") - np.arange(len(order))
    return len(order) - int(span.max()) >= 5


class Release:
    """Проверить вклад нового итога с учетом уже доступных контрастов"""

    def __init__(self, months, official):
        self.basis = [np.ones(months)]
        self.known = []
        for values in official:
            if material(values) >= 5:
                v = np.asarray(values)
                self.known.append(v)
                self.basis.append(v / np.max(np.abs(v)))

    @staticmethod
    def ranks(matrix):
        return (np.linalg.matrix_rank(matrix, tol=1e-9),
                *(np.linalg.matrix_rank(matrix[:, group::5], tol=1e-9) for group in range(5)))

    def allow(self, values):
        if not broad(values):
            return False
        vector = np.asarray(values)
        if any(narrow_difference(vector - other) or narrow_difference(vector + other) for other in self.known):
            return False
        scaled = vector / np.max(np.abs(vector))
        old = self.ranks(np.vstack(self.basis))
        new = self.ranks(np.vstack([*self.basis, scaled]))
        if new[0] > old[0]:
            # Новая независимая связь должна присутствовать в каждой части
            if any(a == b for a, b in zip(old[1:], new[1:], strict=True)):
                return False
            self.basis.append(scaled)
        self.known.append(vector)
        return True

    def both(self, buys, sells):
        # По известной сумме и одному направлению можно вывести другое
        saved = len(self.basis), len(self.known)
        if self.allow(buys) and self.allow(sells):
            return True
        del self.basis[saved[0]:]
        del self.known[saved[1]:]
        return False


def sign(value):
    return "UNKNOWN" if value is None else "NEGATIVE" if value < 0 else "POSITIVE" if value > 0 else "ZERO"


def record(values, public, complete):
    result = mean(values)
    return dict(months=len(values), material_months=material(values),
                mean_bps=round(BP * result, 6) if public else None,
                sign=sign(result) if complete else "UNKNOWN",
                status="OK" if public else "WITHHELD" if complete else "UNKNOWN")


def build(rows, issue):
    complete = not issue and len(rows) == feed.N
    release = Release(len(rows), ([r["public_logs"][key] for r in rows] for key in PUBLIC_LOGS)) if complete else None
    effects, losses, criteria = [], [], {}
    for control in CONTROLS:
        vectors = {key: [r["effects"][control][key] for r in rows] for key in ("total", "buys", "sells", "shortfall")}
        whole = complete and release.allow(vectors["total"])
        sides = complete and release.both(vectors["buys"], vectors["sells"])
        short = complete and release.allow(vectors["shortfall"])
        for label, opened in (("total", whole), ("buys", sides), ("sells", sides), ("shortfall", short)):
            effects.append(dict(arm="hist", control=control, metric=label, **record(vectors[label], opened, complete)))
        criteria[control] = "UNKNOWN" if not complete else (
            "MEAN_BELOW_REQUIRED" if mean(vectors["total"]) < feed.DELTA else "CHECK_INTERVAL"
        )
    for arm in ARMS:
        values = [r["negative_part"][arm] for r in rows]
        public = complete and release.allow(values)
        losses.append(dict(arm=arm, losing_months=sum(v > 0 for v in values), **record(values, public, complete)))
    return dict(
        scope=dict(months=len(rows), ready=sum(r["ready"] for r in rows),
                   matched=sum(r["moved"] > 0 for r in rows),
                   material=sum(r["moved"] > feed.EPS for r in rows)),
        status="STOP" if issue else "OK_CONDITIONAL", stop=issue,
        execution="STOP", annual_risk="UNKNOWN", independent_validation="UNKNOWN",
        experiment=dict(feed_passes=1, new_trading_paths=0, conditional_fee_bps_per_side=round(BP * feed.FEE, 6)),
        purchase_and_sale_identities=len(CONTROLS) * len(rows), threshold_bps=round(BP * feed.DELTA, 6),
        necessary_mean_condition=criteria, effects=effects, losses=losses,
    )
