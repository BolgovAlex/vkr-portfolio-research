"""Точные границы разности на одном совместном порядке за дату"""

from fractions import Fraction as Q
from itertools import product

from pairs89 import brier, check, date_key, inventory, winner

SIDES = ("LOWER", "UPPER")
SCALE = 120**2


def placements(known, missing):
    """По одному представителю каждого слабого порядка относительно узлов"""
    check(len(missing) <= 2, "outside R89 missing count")
    if not missing:
        yield {}
        return
    anchors = sorted({Q(-1), *known.values()})
    slots = []
    for i, a in enumerate(anchors):
        width = (anchors[i+1] - a) / 3 if i+1 < len(anchors) else Q(1)
        slots.append((a, None))
        slots.append((a + width, a + 2*width))
    for indices in product(range(len(slots)), repeat=len(missing)):
        values = {s: slots[idx][0] for s, idx in zip(missing, indices)}
        yield values
        if len(indices) == 2 and indices[0] == indices[1]:
            high = slots[indices[0]][1]
            if high is not None:
                for s in missing:
                    yield values | {s: high}


def differences(row):
    """Разности в единицах 1/14400, в том числе при ничьей"""
    h, b = row["h_numerator"], row["b_numerator"]
    return {result: (b-h)*(b+h-shift) for result, shift in (("I", 240), ("TIE", 120), ("J", 0))}


def direct(rows, values):
    """Независимый пересчет обеих ошибок для всех пар по вектору доходностей"""
    hs = bs = Q()
    for r in rows:
        result = winner(values[r["i"]], values[r["j"]])
        check(not r["winner"] or r["winner"] == result, "changed observation")
        hs += brier(Q(r["h_numerator"], 120), result)
        bs += brier(Q(r["b_numerator"], 120), result)
    return hs / len(rows), bs / len(rows)


def conflicts(rows, known, missing):
    """Один конфликт на сторону и дату, когда его достаточно показать на трех бумагах"""
    year, signal = date_key(rows[0])
    for side in SIDES:
        for x in missing:
            above, below = [], []
            for row in rows:
                i, j = row["i"], row["j"]
                if x not in (i, j):
                    continue
                other = j if i == x else i
                if other not in known:
                    continue
                h, b = row["h_numerator"], row["b_numerator"]
                if h == b:
                    continue
                x_higher = (b > h) == (i == x)
                if side == "UPPER":
                    x_higher = not x_higher
                (above if x_higher else below).append((known[other], other))
            if above and below and max(above)[0] >= min(below)[0]:
                high, hi = max(above)
                low, lo = min(below)
                yield dict(year=year, signal=signal, side=side, unknown_ordinal=x,
                           must_exceed_ordinal=hi, must_exceed_y=str(high),
                           must_fall_below_ordinal=lo, must_fall_below_y=str(low))
                break


def daily_bounds(rows):
    year, signal = date_key(rows[0])
    securities = inventory(rows)
    known = {i: y for i, (_, y) in securities.items() if y is not None}
    missing = tuple(i for i in securities if i not in known)
    fixed, free = 0, []
    for r in rows:
        parts = differences(r)
        if r["status"] == "CONDITIONAL":
            fixed += parts[r["winner"]]
        else:
            check(r["status"] == "UNKNOWN", "outside horizon")
            free.append((r["i"], r["j"], parts))
    relaxed_lo = fixed + sum(min(d.values()) for _, _, d in free)
    relaxed_hi = fixed + sum(max(d.values()) for _, _, d in free)
    best = {}
    count = 0
    for proposal in placements(known, missing):
        count += 1
        values = known | proposal
        total = fixed + sum(delta[winner(values[i], values[j])] for i, j, delta in free)
        if not best or total < best["LOWER"][0]:
            best["LOWER"] = total, values
        if "UPPER" not in best or total > best["UPPER"][0]:
            best["UPPER"] = total, values
    scale = SCALE * len(rows)
    lo, hi = (best[side][0] for side in SIDES)
    check(relaxed_lo <= lo <= hi <= relaxed_hi, "outer bounds")
    result = dict(year=year, signal=signal, known=len(rows)-len(free), unknown=len(free),
                  lower=Q(lo, scale), upper=Q(hi, scale),
                  relaxed_lower=Q(relaxed_lo, scale), relaxed_upper=Q(relaxed_hi, scale),
                  missing_issues=len(missing), cells=count,
                  width_excess=Q(relaxed_hi-relaxed_lo-hi+lo, scale))
    witnesses = []
    for side in SIDES:
        total, vector = best[side]
        check(all(value >= -1 for value in vector.values()), "domain")
        hs, bs = direct(rows, vector)
        check(bs - hs == Q(total, scale), "witness")
        result[side.lower() + "_exact"] = str(bs - hs)
        result[side.lower() + "_h"] = hs
        result[side.lower() + "_b"] = bs
        for i, (security, original) in securities.items():
            witnesses.append(dict(year=year, signal=signal, side=side, ordinal=i,
                                  security_id=security,
                                  status="UNKNOWN" if original is None else "CONDITIONAL",
                                  assigned_y=str(vector[i])))
    return result, witnesses, list(conflicts(rows, known, missing))


def bound_dates(groups):
    bounds, witnesses, incompatible = [], [], []
    for rows in groups.values():
        if rows[0]["status"] == "NO_HORIZON":
            continue
        result, vectors, conflicts_found = daily_bounds(rows)
        bounds.append(result)
        witnesses.extend(vectors)
        incompatible.extend(conflicts_found)
    return bounds, witnesses, incompatible


def pooled_bounds(rows):
    averages = {f: sum(r[f] for r in rows)/len(rows)
                for f in ("lower", "upper", "relaxed_lower", "relaxed_upper")}
    width = averages["upper"] - averages["lower"]
    outer = averages["relaxed_upper"] - averages["relaxed_lower"]
    return dict(periods=len(rows), known=sum(x["known"] for x in rows),
                unknown=sum(x["unknown"] for x in rows), **averages,
                lower_exact=str(averages["lower"]), upper_exact=str(averages["upper"]),
                width=width, relaxed_width=outer, width_excess=outer-width,
                relative_excess=(outer-width)/width if width else None)
