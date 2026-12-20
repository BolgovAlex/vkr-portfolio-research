"""Recheck M weights, KKT, covariance and the exact conversion to shares."""
from fractions import Fraction as Q

from rules import MODES, FEE, V, U, current, need, number, same_keys


def moments(matrix, key):
    cols = list(zip(*matrix))
    mu = [sum(col)/60 for col in cols]
    cov = [[sum(a*b for a, b in zip(x, y))/60-mu[i]*mu[j] for j, y in enumerate(cols)]
           for i, x in enumerate(cols)]
    # LDL pivots by Schur complements, in the unpermuted order.
    reduced = [r[:] for r in cov]
    pivots = []
    for j in range(len(cols)):
        pivot = reduced[j][j]
        need(pivot > 0, key, "nonpositive covariance pivot", "UNKNOWN")
        pivots.append(pivot)
        for i in range(j+1, len(cols)):
            a = reduced[i][j]/pivot
            for t in range(j+1, len(cols)):
                reduced[i][t] -= a*reduced[j][t]
    return mu, cov, min(pivots)


def inspect_position(row, pos, ev, x, w, cap, lam, width, gradient, face):
    need(ev["status"] == "CERTIFIED", row, "uncertified M evidence", "UNKNOWN")
    kind = pos["classification"]
    need((ev["face_label"], ev["classification"]) == (pos["face_label"], kind)
         and pos["face_label"] == face, row, "face mismatch")
    need(x == number(ev["exact_target_fraction"], row) and x >= 0, row, "M target fraction")
    need(number(pos["current"], row) == w, row, "M current position")
    if face == "fixed_zero_outside_universe":
        need(w > 0 and x == 0 and kind == "exit" and number(pos["exit_turnover"], row) == w
             and ev["hold_slack"] == "", row, "M fixed exit")
        return None, Q(0)
    beta = number(pos["name_multiplier"], row)
    alpha = Q(0) if pos["lower_multiplier"] is None else number(pos["lower_multiplier"], row)
    slack = U*cap-x
    need(slack == number(pos["upper_slack"], row) and min(beta, alpha, slack) >= 0
         and alpha*x == beta*slack == 0, row, "bound multiplier or complementarity")
    residual = gradient-lam-beta
    z = number(pos["subgradient"], row)
    need(gradient == number(pos["gradient"], row) and residual == number(pos["residual"], row)
         and residual+alpha == width*z, row, "M gradient or stationarity")
    if face == "hold":
        need(kind == "hold_interior" and x == w > 0 and slack > 0 and abs(z) < 1,
             row, "M kink", "UNKNOWN")
        margin = width-abs(residual)
        need(margin > 0 and ev["hold_slack"] != "" and
             number(ev["hold_slack"], row) == number(pos["hold_slack"], row) == margin and
             number(pos["hold_slack_left"], row) == width+residual and
             number(pos["hold_slack_right"], row) == width-residual,
             row, "M strict margin", "UNKNOWN")
        return margin, beta
    need(ev["hold_slack"] == "" and all(pos[f] is None for f in
         ("hold_slack", "hold_slack_left", "hold_slack_right")), row, "spurious HOLD")
    if face == "zero":
        need(x == 0 and kind == "zero" and alpha > 0 and z == (-1 if w else 1), row, "M zero")
    elif face in ("buy", "top_buy"):
        need(kind == "buy" and x > w and z == 1 and
             (beta > 0 if face == "top_buy" else slack > 0), row, "M purchase")
    else:
        need(False, row, "unsupported M face in this prefix", "UNKNOWN")
    return None, beta


def verify(key, nav, cash, positions, state, evidence, historical):
    ids, matrices, marks = historical
    face = state["fixed_archive_face"]
    same_keys(key, face, ids, "M support")
    same_keys(key, positions, marks, "M instruments")
    for k, (_, price) in positions.items():
        need(marks[k][1] == price, key+(k,), "different mark on common signal")
    equity = sum(n*price for n, price in positions.values())
    need(number(state["cash"], key) == cash and number(state["nav"], key) == nav and
         number(state["marked_equity"], key) == equity and
         equity+cash+number(state["receivables"], key)+number(state["unsettled"], key) == nav,
         key, "M balance")
    need(state["face_conflicts"] == {} and state["archive_risky_face_active"] is True,
         key, "M conflicting face", "UNKNOWN")
    combos = state["combinations"]
    same_keys(key, combos, ("/".join(mode) for mode in MODES), "M evidence")
    out = {k: {} for k in positions}
    stats = {r: moments(mx, key+(r,)) for r, (_, mx) in matrices.items()}
    for mode in MODES:
        label, rep = mode
        group = key+mode
        c = combos["/".join(mode)]
        need(c["status"] == "CERTIFIED" and c["errors"] == [], group, "M certificate", "UNKNOWN")
        same_keys(group, c["positions"], positions, "M evidence")
        lam, width, cap = (number(c[k], group) for k in ("risk_multiplier", "half_width", "capital"))
        need(lam > 0 and width > 0 and 0 < cap <= 1, group, "M multiplier, width or capital")
        mu, cov, pivot = stats[label]
        need(c["positive_covariance_pivots"] == 16 and
             number(c["minimum_covariance_pivot"], group) == pivot, group, "M covariance")
        weights = {k: number(pos["weight"], key+(k,)+mode) for k, pos in c["positions"].items()}
        x = [weights[k] for k in ids]
        gradient = {k: mu[j]-3*sum(v*t for v, t in zip(cov[j], x)) for j, k in enumerate(ids)}
        gross = cap+min(sum(r*t for r, t in zip(row, x)) for row in matrices[label][1])
        need(gross == number(c["gross_min"], group) and gross > 0, group, "M scenario capital")
        total = exits = betas = Q(0)
        for k, (n, price) in positions.items():
            row = key+(k,)+mode
            w = current(n, price, nav, rep)
            margin, beta = inspect_position(
                row, c["positions"][k], evidence[row], weights[k], w, cap, lam, width,
                gradient.get(k), face.get(k, "fixed_zero_outside_universe"))
            total += abs(weights[k]-w)
            if k not in face:
                exits += w
            betas += beta
            out[k][mode] = weights[k], weights[k], margin
        need(number(c["exit_turnover"], group) == exits and number(c["turnover"], group) == total
             and cap == 1-FEE*total, group, "M turnover incl exits")
        need(V*cap-sum(x) == number(c["total_slack"], group) == 0 and
             width == FEE*(1+V*lam+U*betas), group, "M total or fee derivative")
    return out
