"""Check the supplied M4 witness and its lot projection, without solving for weights."""
import hashlib
import struct
from fractions import Fraction as Q

from rules import MODES, FEE, V, U, current, need, number, same_keys, whole


def bounds(raw, key):
    need(type(raw) is list and len(raw) == 2, key, "expected two endpoints")
    l, h = (number(v, key) for v in raw)
    need(l <= h, key, "reversed interval")
    return l, h


def intersects(lo, hi, a, b):
    return lo <= b and a <= hi


def scenario_matrix(raw, key):
    need(len(raw) == 60 and all(len(r) == 16 for r in raw), key, "matrix shape")
    flat = [x for r in raw for x in r]
    need(all(type(x) in (float, int) for x in flat), key, "matrix entry")
    sha = hashlib.sha256(struct.pack("<960d", *flat)).hexdigest()
    return sha, [[Q(x) for x in row] for row in raw]


def check_case(c, key, ids, outside, positions, nav, matrix):
    model, day, interpolation, rep = key
    need(c["status"] == "PASS" and c["stage"] == "complete", key, "M4 incomplete", "UNKNOWN")
    need((c["model"], c["day"], c["ids"]) == (model, day, ids), key, "case identity")
    need(c["sha256"] == matrix[0], key, "matrix fingerprint")
    need(len(c["rank_minor"]) == 16 and all(t["pivot"] != 0 for t in c["rank_minor"]),
         key, "missing rank certificate", "UNKNOWN")
    fields = ("x", "x_bounds", "face", "beta", "beta_bounds", "gradient_bounds")
    need(all(len(c[k]) == 16 for k in fields) and len(c["current_weights"]) == 16+len(outside),
         key, "incomplete coordinates", "UNKNOWN")
    book = (model, day)
    labels = dict(zip(ids, c["face"]))
    for k, face in labels.items():
        need(type(face) is str, book+(k, interpolation, rep), "malformed face")
    caps = [k for k in ids if labels[k].startswith("upper_")]
    holds = [k for k in ids if labels[k] == "hold"]
    zeros = [k for k in ids if labels[k] == "zero"]
    same_keys(book, c["margin"], holds, "hold evidence")
    same_keys(book, c["zero_slack"], zeros, "zero evidence")
    lam0, lam1 = bounds(c["lambda_bounds"], key)
    need(c["active_total"] is True and 0 < lam0 <= number(c["lambda"], key) <= lam1,
         key, "total multiplier")
    dependent = len(caps) == len(zeros) == 8
    need(c["dependent_total"] is dependent, key, "dependent constraints")
    if dependent:
        dl, dh = bounds(c["dual_window"], key)
        need(dl < lam0 <= lam1 < dh, key, "dual window")
    inc = c["inclusion"]
    dim = inc["dimension"]
    need(dim == len(c["free_indices"]) and
         sorted(c["pivot_indices"]+c["free_indices"]) ==
         [j for j, k in enumerate(ids) if k not in holds+zeros], key, "face coordinates")
    if dim:
        need(0 <= number(inc["lipschitz_upper"], key) < 1 and
             number(inc["inclusion_slack_lower"], key) > 0, key, "no inclusion", "UNKNOWN")
    else:
        need(inc["exact_point"] is True, key, "no exact point", "UNKNOWN")
    a0, a1 = bounds(c["after_fee"], key)
    h0, h1 = bounds(c["h_bounds"], key)
    q0, q1 = bounds(c["q_bounds"], key)
    need(0 < a0 <= a1 <= 1 and min(h0, q0, number(c["min_gross_lower"], key)) > 0,
         key, "capital or fee")
    x0 = x1 = t0 = t1 = e = b0 = b1 = Q(0)
    proof = {}
    for j, k in enumerate(ids+outside):
        row = book+(k, interpolation, rep)
        n, price = positions[k]
        w = current(n, price, nav, rep)
        need(w == number(c["current_weights"][j], row), row, "current weight")
        if k in outside:
            need(n > 0, row, "empty forced exit")
            e += w
            proof[k] = (Q(0), Q(0), None)
            continue
        face = labels[k]
        l, r = bounds(c["x_bounds"][j], row)
        lo, hi = bounds(c["beta_bounds"][j], row)
        g0, g1 = bounds(c["gradient_bounds"][j], row)
        need(0 <= l <= number(c["x"][j], row) <= r, row, "target center")
        need(0 <= lo <= number(c["beta"][j], row) <= hi, row, "name multiplier")
        if k in caps:
            need(lo > 0 and intersects(l, r, U*a0, U*a1), row, "active cap")
        else:
            need(hi == 0 and r < U*a0, row, "inactive cap")
        b0, b1 = b0+lo, b1+hi
        d0, d1 = g0-lam1-hi, g1-lam0-lo
        margin = None
        if face == "hold":
            margin = number(c["margin"][k], row)
            need(n > 0 and l <= w <= r and l > 0, row, "HOLD position")
            need(0 < margin <= h0-max(abs(d0), abs(d1)),
                 row, "unproved strict HOLD", "UNKNOWN")
            l = r = w
        elif face == "zero":
            saved = number(c["zero_slack"][k], row)
            guaranteed = (-h1 if w else h0)-d1
            need(r == 0 and 0 < saved <= (-h0 if w else h1)-d0 and guaranteed > 0,
                 row, "zero slack")
        elif face in ("buy", "upper_buy", "sell", "upper_sell"):
            buy = face.endswith("buy")
            need((l > w if buy else 0 < l <= r < w), row, "side of trade")
            need(intersects(d0, d1, h0, h1) if buy else intersects(d0, d1, -h1, -h0),
                 row, "moving stationarity")
        else:
            need(False, row, "unrecognized face")
        proof[k] = (l, r, margin)
        x0, x1 = x0+l, x1+r
        t0 += max(0, l-w, w-r)
        t1 += max(abs(l-w), abs(r-w))
    # M4 records the exit as a decimal on its 10^-44 reporting grid.
    need(abs(number(c["exit_weight"], key)-e) <= Q(1, 10**44), key, "exit weight")
    p, q = bounds(c["turnover"], key)
    need(intersects(p, q, t0+e, t1+e) and intersects(a0, a1, 1-FEE*q, 1-FEE*p),
         key, "turnover incl exits")
    need(intersects(x0, x1, V*a0, V*a1), key, "active total")
    need(intersects(h0, h1, FEE*(q0+V*lam0+U*b0), FEE*(q1+V*lam1+U*b1)),
         key, "fee derivative")
    return proof, labels


def verify(key, nav, cash, positions, data, evidence):
    model, day = key
    s = data["state"]
    ids, outside = s["ids"], s["outside"]
    need((s["model"], s["day"]) == key and
         s["branch"] == {"B": "boosted_standard", "H": "historical_standard"}[model] and
         s["forecast"] == {"B": "boosted_market", "H": "history"}[model],
         key, "certificate identity")
    need(len(ids) == 16 and len(set(ids+outside)) == len(ids+outside), key, "universe")
    same_keys(key, positions, ids+outside, "instrument")
    same_keys(key, s["positions"], positions, "state position")
    need(nav == number(s["nav_usd"], key) and cash == number(s["available_usd"], key),
         key, "NAV or cash mismatch")
    equity = sum(n*price for n, price in positions.values())
    need(nav == equity+cash+number(s["claims_usd"], key)+number(s["unsettled_usd"], key),
         key, "state balance")
    for k, (n, price) in positions.items():
        rec = s["positions"][k]
        need(type(rec["held"]) is int and n == rec["held"] and price == number(rec["price"], key+(k,)),
             key+(k,), "position or mark")
    same_keys(key, data["matrices"], ("once", "separate"), "matrix")
    matrices = {label: scenario_matrix(raw, key+(label,)) for label, raw in data["matrices"].items()}
    cases = {}
    for c in data["cases"]:
        mode = c["rounding"], c["current"]
        need(mode not in cases, key+mode, "duplicate representation")
        cases[mode] = c
    same_keys(key, cases, MODES, "M4 evidence")
    out = {k: {} for k in positions}
    for mode in MODES:
        items, labels = check_case(cases[mode], key+mode, ids, outside, positions, nav, matrices[mode[0]])
        for k, item in items.items():
            row = key+(k,)
            face = labels.get(k, "exit")
            if face == "zero":
                kind = "LIQUIDATE" if positions[k][0] else "ZERO"
            else:
                kind = face.split("_")[-1].upper()
            ev = evidence[row]
            need((kind, face) == (ev["classification"], ev["face"]), row+mode, "face mismatch")
            out[k][mode] = item
    return out, ids, matrices


def check_projection(key, evidence, proof):
    row = evidence[key]
    margin = proof["margin"]
    need((row["margin_min"] == "" if margin is None else number(row["margin_min"], key) == margin),
         key, "minimum HOLD margin")
    need((number(row["shares_lower"], key), number(row["shares_upper"], key)) ==
         (proof["low"], proof["high"]), key, "share enclosure")
    names = ("sep_exact_lots", "sep_binary_lots", "once_exact_lots", "once_binary_lots")
    need([whole(row[n], key) for n in names] == proof["floors"], key, "mechanical lots")
