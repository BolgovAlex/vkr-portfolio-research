"""Независимая проверка R22 по центру и оператору, без запуска поиска"""

import csv
import hashlib
import json
import math
import struct
import sys
from bisect import bisect_right
from fractions import Fraction as Q
from pathlib import Path


F, U, V = Q(3, 10000), Q(1, 10), Q(4, 5)
RHO, EPS = Q(1, 10**24), Q(1, 10**68)
N = 16


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def interpolate(prob, quantiles, mode):
    a, b, c = quantiles
    knots = (0., .05, .5, .95, 1.)
    values = (max(-1., a - (b-a)/6), a, b, c, c + (c-b)/6)
    i = bisect_right(knots, prob) - 1
    step = prob - knots[i]
    slope = (values[i+1] - values[i]) / (knots[i+1] - knots[i])
    if mode == "separate":
        return values[i] + step * slope
    if hasattr(math, "fma"):
        return math.fma(step, slope, values[i])
    return float(Q(values[i]) + Q(step) * Q(slope))


def scenarios(data, model, mode):
    key = {"H": "history", "B": "boosted_market"}[model]
    check(set(data["forecasts"]) == {key} and data["weight"] == "1/60", "forecast")
    quantiles, ranks = data["forecasts"][key], data["ranks"]
    check(len(quantiles) == N and len(ranks) == 60 and all(len(r) == N for r in ranks), "shape")
    grid = [(i + .5)/60 for i in range(60)]
    check(all(sorted(col) == grid for col in zip(*ranks)), "ranks")
    result = [[interpolate(u, q, mode) for u, q in zip(row, quantiles)] for row in ranks]
    payload = b"".join(struct.pack("<16d", *row) for row in result)
    return [[Q(x) for x in row] for row in result], hashlib.sha256(payload).hexdigest()


def rank_test(matrix):
    # Целочисленное исключение Барейса после снятия общих двоичных знаменателей
    scale = max(x.denominator for row in matrix for x in row)
    table = [[int((x-y)*scale) for x, y in zip(row, matrix[0])] for row in matrix[1:]]
    prev = 1
    for i in range(N):
        pivot = next((k for k in range(i, len(table)) if table[k][i]), None)
        check(pivot is not None, "rank")
        table[i], table[pivot] = table[pivot], table[i]
        lead = table[i][i]
        for row in table[i+1:]:
            for j in range(i+1, N):
                row[j], rem = divmod(lead * row[j] - table[i][j] * row[i], prev)
                check(rem == 0, "integer elimination")
        prev = lead
    return abs(prev).bit_length()


def mean_floor(values):
    # Для каждого среднего ошибка меньше EPS
    return sum(x // EPS for x in values) * EPS / 60


def inclusion(matrix, wealth, free, ref, inverse):
    # Норма Якобиана в центре плюс оценка изменения 1/G² на всем кубе
    n = len(free)
    check(len(inverse) == n and all(len(row) == n for row in inverse), "inverse shape")
    if n == 0:
        check(min(wealth) > 0, "G")
        return [sum(r/w for r, w in zip(col, wealth))/60 for col in zip(*matrix)], Q(0), min(wealth), Q(0), Q(0)

    b = [[row[i] - row[ref] for i in free] for row in matrix]
    shift = RHO * max(sum(map(abs, row)) for row in b)
    lower = min(wealth) - shift
    check(lower > 0, "G")
    g = [mean_floor(r/w for r, w in zip(col, wealth)) for col in zip(*matrix)]
    err = EPS + shift * max(abs(x) for row in matrix for x in row) / lower**2
    hessian = [[mean_floor(row[i]*row[j]/w**2 for row, w in zip(b, wealth))
                for j in range(n)] for i in range(n)]
    err_h = EPS + 2 * max(abs(x) for row in b for x in row)**2 * shift / lower**3
    c_norm = max(sum(map(abs, row)) for row in inverse)
    delta = c_norm * (max(abs(g[i] - g[ref]) for i in free) + 2 * EPS)
    slope = max(sum(abs(int(i == j) - sum(row[k] * hessian[k][j] for k in range(n)))
                    for j in range(n)) for i, row in enumerate(inverse)) + n * c_norm * err_h
    check(slope < 1 and delta + slope * RHO <= RHO, "cube")
    return g, err, lower, slope, delta / RHO + slope


def kkt(proof, g, err, current, capital, caps, zeros, holds, ref):
    # Тождество 1 = A E[1/G] + x'g устраняет E[1/G] из формулы h
    sign = {i: (1 if proof["face"][i] == "cap+" else -1) for i in caps}
    sign.update({i: (-1 if current[i] else 1) for i in zeros})
    lam_l, lam_r = map(Q, proof["lambda"])
    if ref is None:
        h = F / (capital * (1 + F * U * sum(sign[i] for i in caps)))
        h_err = 0
        left = max([Q(0)] + [g[i] - h * sign[i] for i in zeros])
        right = min(g[i] - h * sign[i] for i in caps)
        l, r = map(Q, proof["dual_window"])
        check(left <= l < lam_l == lam_r == (l+r)/2 < r <= right, "dual window")
        lam, lam_err = lam_l, 0
    else:
        coeff = F / (capital * (1 + F * V))
        h = coeff * (1 + sum(current[i] * (g[ref] - g[i]) for i in holds))
        h_err = coeff * 2 * err * sum(current[i] for i in holds)
        lam, lam_err = g[ref] - h, err + h_err

    # Строгие знаки следуют из независимой оценки, сверка полей отдельно
    margins = [h - h_err, lam - lam_err]
    uncertainty = err + lam_err + h_err
    margins.extend(g[i] - lam - sign[i]*h - uncertainty for i in caps)
    margins.extend(lam + sign[i]*h - g[i] - uncertainty for i in zeros)
    margins.extend(h - abs(g[i]-lam) - uncertainty for i in holds)
    check(min(margins) > 0, "KKT")
    h_l, h_r = map(Q, proof["h"])
    check(max(h_l, h-h_err) <= min(h_r, h+h_err) and h_l > 0, "h")
    check(max(lam_l, lam-lam_err) <= min(lam_r, lam+lam_err) and lam_l > 0, "lambda")
    check(all(len(proof[k]) == N for k in ("g", "alpha", "beta", "hold_margin")), "KKT shape")
    for i, (value, bounds) in enumerate(zip(g, proof["g"])):
        l, r = map(Q, bounds)
        check(max(l, value-err) <= min(r, value+err), "g")
        alpha, beta, margin = (0, 0), (0, 0), None
        if i in caps:
            beta = (l - lam_r - (h_r if sign[i] > 0 else -h_l),
                    r - lam_l - (h_l if sign[i] > 0 else -h_r))
            check(beta[0] > 0, "beta")
        elif i in zeros:
            alpha = (lam_l - r + (h_l if sign[i] > 0 else -h_r),
                     lam_r - l + (h_r if sign[i] > 0 else -h_l))
            check(alpha[0] > 0, "alpha")
        elif i in holds:
            margin = h_l - max(lam_r - l, r - lam_l)
            check(margin > 0, "hold slack")
        else:
            check(l <= lam_r + h_r and r >= lam_l + h_l, "free gradient")
        check(tuple(map(Q, proof["alpha"][i])) == alpha, "alpha record")
        check(tuple(map(Q, proof["beta"][i])) == beta, "beta record")
        saved = proof["hold_margin"][i]
        check((None if saved is None else Q(saved)) == margin, "hold record")
    return min(margins)


def audit(proof, matrix, current, exit_weight):
    face = proof["face"]
    check(len(face) == N and set(face) <= {"zero", "buy", "hold", "cap+", "cap-"}, "face")
    zeros = [i for i, f in enumerate(face) if f == "zero"]
    caps = [i for i, f in enumerate(face) if f.startswith("cap")]
    buys = [i for i, f in enumerate(face) if f == "buy"]
    holds = [i for i, f in enumerate(face) if f == "hold"]
    check((buys and "cap-" not in face) or (not buys and not holds and len(caps) == 8), "structure")
    free, ref = buys[:-1], buys[-1] if buys else None
    capital = Q(proof["A"])
    check(capital > 0 and len(proof["center"]) == len(free), "center")
    x, radius = [Q(0)] * N, [Q(0)] * N
    for i in caps:
        x[i] = U * capital
        check((x[i] > current[i]) if face[i] == "cap+" else (x[i] < current[i]), "cap side")
    for i in holds:
        x[i] = current[i]
        check(0 < x[i] < U * capital, "hold")
    if buys:
        for i, y in zip(free, proof["center"]):
            x[i], radius[i] = Q(y), RHO
        x[ref], radius[ref] = V * capital - sum(x), len(free) * RHO
        for i in buys:
            check(current[i] < x[i] - radius[i] and x[i] + radius[i] < U * capital, "buy")
    turnover = exit_weight + sum(abs(y-c) for y, c in zip(x, current))
    check(list(map(Q, proof["c"])) == current and Q(proof["e"]) == exit_weight, "current")
    check(Q(proof["T"]) == turnover, "turnover record")
    check(capital == 1 - F * turnover and sum(x) == V * capital, "turnover")
    check([[y-r, y+r] for y, r in zip(x, radius)] == [list(map(Q, pair)) for pair in proof["x"]], "x")
    wealth = [capital + sum(y*r for y, r in zip(x, row)) for row in matrix]
    widths = [RHO * sum(abs(row[i] - row[ref]) for i in free) for row in matrix]
    check([[w-d, w+d] for w, d in zip(wealth, widths)] ==
          [list(map(Q, pair)) for pair in proof["gross"]], "scenario record")
    inverse = [list(map(Q, row)) for row in proof["inverse"]]
    g, err, lower, slope, ratio = inclusion(matrix, wealth, free, ref, inverse)
    margin = kkt(proof, g, err, current, capital, caps, zeros, holds, ref)
    return dict(dim=len(free), caps=len(caps), holds=len(holds),
                min_G_lower=f"{math.floor(lower * 10**10)}e-10",
                min_margin_lower=f"{math.floor(margin * 10**12)}e-12",
                L_upper=f"{math.ceil(slope * 10**30)}e-30",
                inclusion_ratio_upper=f"{math.ceil(ratio * 10**30)}e-30")


def main(source, out):
    state, = rows(source / "state.csv")
    model, signal = state["model"], state["signal"]
    data = json.loads((source / "forecast.json").read_text(encoding="utf-8"))
    ids = data["ids"]
    check(signal == data["signal"] and len(ids) == len(set(ids)) == N, "input keys")
    holdings = rows(source / "holdings.csv")
    weights = {r["security_id"]: int(r["held_shares"]) * Q(r["mark_usd"]) / Q(state["nav_usd"])
               for r in holdings}
    check(len(weights) == len(holdings) and set(ids) <= weights.keys(), "holdings")
    proofs = json.loads((out / "proof.json").read_text(encoding="utf-8"))
    result = []
    for mode in ("separate", "once"):
        matrix, sha = scenarios(data, model, mode)
        bits = rank_test(matrix)
        for representation in ("exact", "binary64"):
            found = [item for item in proofs if (item["interp"], item["current"]) == (mode, representation)]
            if not found:
                raise KeyError((mode, representation))
            proof, = found
            check(proof["matrix_sha256"] == sha, "matrix")
            w = weights if representation == "exact" else {i: Q(float(v)) for i, v in weights.items()}
            metrics = audit(proof, matrix, [w[i] for i in ids], sum(x for i, x in w.items() if i not in ids))
            result.append(dict(interp=mode, current=representation, rank=N, minor_bits=bits,
                               matrix_sha256=sha, **metrics))
    check(len(proofs) == 4, "proof count")
    return dict(model=model, signal=signal, status="PASS", systems=result)


if __name__ == "__main__":
    try:
        print(json.dumps(main(*map(Path, sys.argv[1:])), sort_keys=True))
    except (OSError, KeyError) as exc:
        print(json.dumps(dict(status="UNKNOWN", key=Path(sys.argv[1]).name, reason=str(exc))))
        sys.exit(3)
    except (ValueError, TypeError, IndexError, ArithmeticError) as exc:
        print(json.dumps(dict(status="STOP", key=Path(sys.argv[1]).name, reason=str(exc))))
        sys.exit(2)
