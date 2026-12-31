"""Проверки рангов и разового перевода без пересчета состояния счета"""

from dataclasses import dataclass
from math import fsum, isfinite, sqrt

import numpy as np
from scipy.stats import rankdata

from r135 import feed
from r135.results.sol_1.api import Invalid, finite_vector


CONTROLS = ("reversal", "historical", "boost")
METHODS = ("ridge", *CONTROLS)
CONSTRAINTS = ("DONOR_PURCHASE", "RECIPIENT_CAP", "ONE_PERCENT")


def sign(value):
    return int(value > 0) - int(value < 0)


@dataclass(frozen=True)
class Correlation:
    cross: int
    product: int

    def value(self):
        return self.cross / sqrt(self.product)

    def versus(self, other):
        """Сравнить два Спирмена с точным учетом ничьих"""
        left, right = sign(self.cross), sign(other.cross)
        if left != right:
            return sign(left - right)
        return left * sign(self.cross ** 2 * other.product - other.cross ** 2 * self.product)


def centered_ranks(values):
    order = rankdata(values, method="average")
    return (2 * order - (len(order) + 1)).astype(np.int64)


def top_quarter(scores, actual):
    """Доходность верхней четверти минус доходность равных долей состава"""
    n = len(scores)
    k = (n + 3) // 4
    border = np.partition(scores, n - k)[n - k]
    above = scores > border
    tied = scores == border
    seats = k - np.count_nonzero(above)
    selected = (fsum(actual[above]) + seats * (fsum(actual[tied]) / np.count_nonzero(tied))) / k
    return selected - fsum(actual) / n


def rankings(scores, actual):
    """Сохранить полное сечение и отличить константу от отсутствия исхода"""
    if len(actual) < 2:
        raise Invalid("OUTCOME_SHAPE")
    size = len(actual)
    vectors = {name: finite_vector(scores.get(name), 1, "MISSING_SCORE") for name in METHODS}
    if any(len(values) != size for values in vectors.values()):
        raise Invalid("SCORE_SHAPE")

    constants = {name: bool(np.all(values == values[0])) for name, values in vectors.items()}
    unknown = sum(v is None for v in actual)
    if unknown:
        return {"support": "INCOMPLETE", "missing_assets": unknown, "constants": constants, "metrics": {}}

    response = finite_vector(actual, 1, "INVALID_OUTCOME")
    target = centered_ranks(response)
    target_power = int(target @ target)
    if not target_power:
        return {"support": "CONSTANT_ACTUAL", "missing_assets": 0, "constants": constants, "metrics": {}}

    metrics = {}
    for name, scores in vectors.items():
        if constants[name]:
            continue
        vector = centered_ranks(scores)
        metrics[name] = (
            Correlation(int(target @ vector), target_power * int(vector @ vector)),
            top_quarter(scores, response),
        )
    return {"support": "COMPLETE", "missing_assets": 0, "constants": constants, "metrics": metrics}


def differences(metrics, control):
    if "ridge" not in metrics or control not in metrics:
        return None
    ridge, ridge_q = metrics["ridge"]
    simple, simple_q = metrics[control]
    direction = ridge.versus(simple)
    left, right = ridge.value(), simple.value()
    return {
        "ridge_rho": left, "control_rho": right, "delta_rho": left - right if direction else 0.0,
        "rho_direction": direction, "ridge_quarter": ridge_q, "control_quarter": simple_q,
        "delta_quarter": ridge_q - simple_q,
    }


def transfer(row):
    """Проверить геометрию уже выбранного общего перевода Ridge"""
    if not row["ready"]:
        return {"status": "NOT_READY"}
    if not row["rank_ok"]:
        return {"status": "WARMUP"}
    order = row["order"]
    x, c, e = order["x"], order["c"], order["e"]
    score = finite_vector(row["scores"].get("ridge"), 1, "MISSING_RIDGE_SCORE")
    move = row["moves"]["ridge"]
    y = row["weights"]["ridge"]
    if len(x) != len(c) or len(score) != len(x) or len(y) != len(x):
        raise Invalid("TRANSFER_SHAPE")
    if not all(isfinite(value) for value in (*x, *c, *y, e, order["fee"], order["turnover"])):
        raise Invalid("TRANSFER_NONFINITE")
    a = 1 - order["fee"]
    cap = 0.1 * a

    donors = [(i, u - v) for i, (u, v) in enumerate(zip(x, c, strict=True)) if u > v]
    recipients = [(j, cap - u) for j, (u, v) in enumerate(zip(x, c, strict=True)) if v <= u < cap]
    # Перебираются только пары разрешенного общего правила, зависимые от текущего сигнала
    feasible = [
        (float(score[j]) - float(score[i]), min(purchase, headroom, feed.LIMIT), i, j)
        for i, purchase in donors for j, headroom in recipients if i != j
    ]
    better = [pair for pair in feasible if pair[0] > 0]
    information = {
        "status": "MOVED", "score_ties": int(len(set(score)) != len(score)),
        "best_gap_ties": 0, "d": 0.0, "constraints": (),
        "feasible_pairs": len(feasible), "improving_pairs": len(better),
        "stock_error": 0.0, "turnover_error": 0.0, "cap_excess": 0.0,
    }
    if move is None:
        if better or tuple(y) != tuple(x):
            raise Invalid("MISSING_FEASIBLE_TRANSFER")
        information["status"] = (
            "CONSTANT_SCORE" if np.all(score == score[0]) else
            "NO_FEASIBLE_PAIR" if not feasible else "NO_POSITIVE_GAP"
        )
        return information

    if not better:
        raise Invalid("UNSUPPORTED_TRANSFER")
    gap, limit, i, j = max(better, key=lambda pair: (pair[0], pair[1], -pair[2], -pair[3]))
    source, receiver, amount = move
    if (source, receiver, amount) != (i, j, limit):
        raise Invalid("TRANSFER_PRIORITY")
    upto = (x[i] - c[i], cap - x[j], feed.LIMIT)
    expected = list(x)
    expected[i] -= amount
    expected[j] += amount
    total_error = abs(fsum(y) - fsum(x))
    turnover_error = abs(e + fsum(abs(u - v) for u, v in zip(y, c, strict=True)) - order["turnover"])
    excess = max(0.0, max(y) - cap, fsum(y) - 0.8 * a, -min(y))
    if (
        any(abs(u - v) > feed.TOL for u, v in zip(y, expected, strict=True))
        or max(total_error, turnover_error, excess) > feed.TOL
    ):
        raise Invalid("TRANSFER_INVARIANT")
    return {
        **information,
        "d": amount,
        "best_gap_ties": sum(p[0] == gap for p in better) - 1,
        "constraints": tuple(label for label, bound in zip(CONSTRAINTS, upto, strict=True) if amount == bound),
        "stock_error": total_error, "turnover_error": turnover_error, "cap_excess": excess,
    }
