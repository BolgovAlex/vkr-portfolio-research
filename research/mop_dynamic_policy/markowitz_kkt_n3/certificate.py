"""Exact checks of one archived Markowitz face"""

from dataclasses import dataclass
from fractions import Fraction as F


FEE = F(3, 10_000)
RISKY = F(4, 5)
NAME = F(1, 10)
GAMMA = 3
MIN_GROSS = F(1, 10**9)
ZERO = F(0)
SIGNS = {"buy": 1, "sell": -1, "top_buy": 1, "top_sell": -1}


@dataclass(frozen=True)
class Face:
    labels: dict
    risky_active: bool
    archive_capital: F
    conflicts: dict


def candidate(case, tolerance):
    ids = case["universe"]
    current = case["current_weights"]["exact"]
    saved = {k: F(case["targets"][k]) for k in current}
    capital = 1 - FEE * sum(abs(saved[k] - current[k]) for k in current)
    labels, conflicts = {}, {}
    for key in ids:
        w, u = saved[key], current[key]
        options = [kind for kind, near in (
            ("zero", abs(w) <= tolerance),
            ("hold", u > 0 and abs(w - u) <= tolerance),
            ("top", abs(w - NAME * capital) <= tolerance),
        ) if near]
        if len(options) > 1:
            conflicts[key] = options
        direction = "buy" if w > u else "sell"
        kind = options[0] if options else direction
        if kind == "top":
            kind = "top_" + direction
        labels[key] = kind
    total_active = abs(sum(saved.values()) - RISKY * capital) <= tolerance
    return Face(labels, total_active, capital, conflicts)


def dot(a, b):
    return sum((x * y for x, y in zip(a, b, strict=True)), ZERO)


def moments(matrix, names):
    if len(matrix) != 60 or any(len(row) != len(names) for row in matrix):
        raise ValueError("Invalid 60-row Markowitz law")
    rows = [tuple(map(F, row)) for row in matrix]
    if min(map(min, rows)) < -1:
        raise ValueError("Return below -100 percent")
    columns = list(zip(*rows, strict=True))
    mean = [sum(column) / 60 for column in columns]
    cov = [[dot(x, y) / 60 - mx * my for y, my in zip(columns, mean, strict=True)]
           for x, mx in zip(columns, mean, strict=True)]
    return rows, mean, cov


def covariance_pivots(matrix):
    """Positive exact Schur pivots certify strict concavity on the eligible coordinates"""
    a = [row.copy() for row in matrix]
    pivots = []
    for i, row in enumerate(a):
        p = row[i]
        pivots.append(p)
        if p <= 0:
            break
        for j in range(i + 1, len(a)):
            factor = a[j][i] / p
            for k in range(i + 1, len(a)):
                a[j][k] -= factor * row[k]
    return pivots


def linear_solution(matrix, rhs):
    a = [row + [value] for row, value in zip(matrix, rhs, strict=True)]
    n = len(a)
    for i in range(n):
        best = next((j for j in range(i, n) if a[j][i]), None)
        if best is None:
            return None
        a[i], a[best] = a[best], a[i]
        for j in range(i + 1, n):
            factor = a[j][i] / a[i][i]
            for k in range(i + 1, n + 1):
                a[j][k] -= factor * a[i][k]
    x = [ZERO] * n
    for i in reversed(range(n)):
        x[i] = (a[i][-1] - dot(a[i][i + 1:n], x[i + 1:n])) / a[i][i]
    if any(dot(row, x) != y for row, y in zip(matrix, rhs, strict=True)):
        raise ArithmeticError("Nonzero exact system residual")
    return x


def face_system(names, current, face, mean, cov):
    held_at_target = {i: current[k] for i, k in enumerate(names) if face.labels[k] == "hold"}
    moving = [i for i, k in enumerate(names) if face.labels[k] in SIGNS]
    direction = {i: SIGNS[face.labels[names[i]]] for i in moving}
    capped = [i for i in moving if face.labels[names[i]].startswith("top_")]
    fixed_turnover = (sum((u for k, u in current.items() if k not in face.labels), ZERO)
                      + sum((current[k] for k in names if face.labels[k] == "zero"), ZERO)
                      - sum((direction[i] * current[names[i]] for i in moving), ZERO))
    capital_constant = 1 - FEE * fixed_turnover
    matrix, rhs = [], []
    for i in moving:
        s = direction[i]
        row = [GAMMA * cov[i][j] for j in moving]
        if face.risky_active:
            row.append(1 + FEE * RISKY * s)
        row.extend(F(int(i == j)) + FEE * NAME * s for j in capped)
        matrix.append(row)
        rhs.append(mean[i] - FEE * s -
                   GAMMA * sum((cov[i][j] * w for j, w in held_at_target.items()), ZERO))
    dual_count = int(face.risky_active) + len(capped)
    if face.risky_active:
        matrix.append([1 + RISKY * FEE * direction[j] for j in moving] + [ZERO] * dual_count)
        rhs.append(RISKY * capital_constant - sum(held_at_target.values(), ZERO))
    for i in capped:
        matrix.append([F(int(i == j)) + NAME * FEE * direction[j] for j in moving] + [ZERO] * dual_count)
        rhs.append(NAME * capital_constant)

    return matrix, rhs, moving, capped, held_at_target


def hold_status(residual, half_width):
    slack = half_width - abs(residual)
    if slack > 0:
        return "hold_interior", slack
    if slack == 0:
        return "hold_boundary", slack
    return "hold_invalid", slack


def check(names, current, face, law, weights, lam, beta):
    rows, mean, cov = law
    eligible = set(names)
    exited = {k: u for k, u in current.items() if k not in eligible}
    turnover = sum((abs(weights[k] - u) for k, u in current.items()), ZERO)
    exit_turnover = sum(exited.values(), ZERO)
    capital = 1 - FEE * turnover
    width = FEE * (1 + RISKY * lam + NAME * sum(beta.values(), ZERO))
    final = [weights[k] for k in names]
    total_slack = RISKY * capital - sum(final, ZERO)
    gross_min = min(capital + dot(row, final) for row in rows)
    details, errors = {}, []

    def checked(condition, check, value, key=None):
        if not condition:
            errors.append({"check": check, "security_id": key, "residual": value})

    checked(all(u >= 0 for u in current.values()) and sum(current.values(), ZERO) <= 1,
            "current_weights", sum(current.values(), ZERO))
    checked(all(weights[k] == 0 for k in exited), "exit_targets", sum((weights[k] for k in exited), ZERO))
    checked(capital > 0, "positive_capital", capital)
    checked(gross_min >= MIN_GROSS, "scenario_gross_floor", gross_min - MIN_GROSS)
    checked(lam >= 0, "nonnegative_risky_multiplier", lam)
    checked(total_slack >= 0 and (total_slack == 0) == face.risky_active,
            "risky_face", total_slack)
    checked(lam * total_slack == 0, "risky_complementarity", lam * total_slack)
    checked(width > 0, "positive_subgradient_width", width)
    for i, key in enumerate(names):
        w, u = weights[key], current[key]
        kind = face.labels[key]
        upper_slack = NAME * capital - w
        active_upper = kind.startswith("top_")
        mu_upper = beta[key]
        checked(w >= 0, "nonnegative_target", w, key)
        checked(upper_slack >= 0 and (upper_slack == 0) == active_upper, "name_face", upper_slack, key)
        checked(mu_upper >= 0, "nonnegative_name_multiplier", mu_upper, key)
        checked(mu_upper * upper_slack == 0, "name_complementarity", mu_upper * upper_slack, key)
        gradient = mean[i] - GAMMA * dot(cov[i], final)
        residual = gradient - lam - mu_upper
        lower = margin = subgradient = None
        if kind == "hold":
            classification, margin = hold_status(residual, width)
            checked(w == u and u > 0, "hold_face", w - u, key)
            checked(margin >= 0, "hold_subgradient", margin, key)
            if width:
                subgradient = residual / width
        elif kind == "zero":
            classification = "zero"
            subgradient = F(-1 if u else 1)
            lower = width * subgradient - residual
            checked(w == 0, "zero_face", w, key)
            checked(lower >= 0, "nonnegative_lower_multiplier", lower, key)
            checked(lower * w == 0, "lower_complementarity", lower * w, key)
        else:
            classification = "buy" if SIGNS[kind] > 0 else "sell"
            subgradient = F(SIGNS[kind])
            checked(w > 0 and subgradient * (w - u) > 0, "trade_sign", w - u, key)
            checked(residual == width * subgradient, "stationarity", residual - width * subgradient, key)
        details[key] = {
            "classification": classification, "face_label": kind, "weight": w, "current": u,
            "gradient": gradient, "name_multiplier": mu_upper, "lower_multiplier": lower,
            "upper_slack": upper_slack, "subgradient": subgradient,
            "residual": residual, "hold_slack_left": width + residual if kind == "hold" else None,
            "hold_slack_right": width - residual if kind == "hold" else None, "hold_slack": margin,
        }
    for key, u in exited.items():
        details[key] = {"classification": "exit", "face_label": "fixed_zero_outside_universe",
                        "weight": weights[key], "current": u, "exit_turnover": u}
    return {
        "status": "CERTIFIED" if not errors else "UNKNOWN",
        "errors": errors, "positions": details, "risk_multiplier": lam,
        "half_width": width, "capital": capital, "gross_min": gross_min,
        "total_slack": total_slack, "turnover": turnover, "exit_turnover": exit_turnover,
    }


def certify(names, current, face, law, pivots):
    if face.conflicts:
        return {"status": "UNKNOWN", "errors": [{"check": "ambiguous_archive_face", "residual": face.conflicts}]}
    if len(pivots) != len(names) or min(pivots) <= 0:
        return {"status": "UNKNOWN", "errors": [{"check": "positive_definiteness", "residual": pivots[-1]}]}
    _, mean, cov = law
    matrix, rhs, moving, capped, fixed = face_system(names, current, face, mean, cov)
    solution = linear_solution(matrix, rhs)
    if solution is None:
        return {"status": "UNKNOWN", "errors": [{"check": "singular_face_system", "dimension": len(matrix)}]}
    weights = dict.fromkeys(current, ZERO)
    weights.update({names[j]: w for j, w in fixed.items()})
    weights.update({names[j]: w for j, w in zip(moving, solution[:len(moving)], strict=True)})
    lam = solution[len(moving)] if face.risky_active else ZERO
    start = len(moving) + int(face.risky_active)
    beta = dict.fromkeys(names, ZERO)
    beta.update({names[i]: value for i, value in zip(capped, solution[start:], strict=True)})
    proof = check(names, current, face, law, weights, lam, beta)
    proof["system_dimension"] = len(matrix)
    proof["positive_covariance_pivots"] = len(pivots)
    proof["minimum_covariance_pivot"] = min(pivots)
    return proof
