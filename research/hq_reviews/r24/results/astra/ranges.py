"""Достижимые края на общем ряде и внешняя оценка на раздельных рядах"""
from fractions import Fraction as F
from itertools import product

from books import DATES, MODELS, MODES, PAIRS, RADII, RATE, check, prices, revalue


def cost(pool, model, u, k, t):
    q = min(pool.qty(model), k)
    walk = u*max(q-t, 0)
    return walk+RATE*(q*pool.C+pool.d*walk)


def local(pool, radius, mode, x, y, nx, ny):
    u = pool.cap(radius)
    amounts = {}
    for k in ([pool.N] if mode == "FULL_CAP" else range(pool.N+1)):
        knots = {0, min(pool.qty(x), k), min(pool.qty(y), k), k}
        values = [(10000*(cost(pool, y, u, k, t)/ny-cost(pool, x, u, k, t)/nx), k, t)
                  for t in sorted(knots)]
        amounts[k] = (min(values), max(values, key=lambda a: a[0]))
    return amounts


def difference(returns, x, y):
    return returns[x]["return_bp"]-returns[y]["return_bp"]


def separate(books, pools, radius, mode):
    result = {}
    for m in MODELS:
        low = high = F(0)
        for pool in pools:
            qty, u = pool.qty(m), pool.cap(radius)
            low += RATE*qty*pool.C if mode == "FULL_CAP" else F(0)
            high += qty*(u+RATE*(pool.C+pool.d*u))
        book = books[m]
        result[m] = tuple(10000*((book.base-v)/book.nav0-1) for v in (high, low))
    return result


def signs(archive, lo, hi, name):
    check(lo <= archive <= hi, name, "archive outside")
    return {name+"_strict": int(lo > 0 or hi < 0),
            name+"_touch": int(lo == 0 or hi == 0),
            name+"_opposite": int(archive*lo < 0 or archive*hi < 0),
            name+"_contains_zero": int(lo <= 0 <= hi)}


def extremes(parts):
    # При равенстве сохраняем наименьшую емкость и число начальных акций по C
    low = [min(v[0] for v in block.values()) for block in parts]
    high = [min((v[1] for v in block.values()), key=lambda a: (-a[0], a[1], a[2])) for block in parts]
    return low, high


def zero_case(key, books, pools, base, parts, low, high, rows):
    x, y = key["pair"].split("-")
    mode, radius = key["mode"], key["radius"]
    kl, kh = [v[1] for v in low], [v[1] for v in high]
    options = [kl, kh, [p.N for p in pools]]
    if mode == "FREE_CAP":
        options.append([0]*len(pools))
        options.extend(kh[:i]+kl[i:] for i in range(1, len(pools)))
    for ks in options:
        ends = [part[k] for part, k in zip(parts, ks)]
        lo = base+sum(a[0] for a, _ in ends)
        hi = base+sum(b[0] for _, b in ends)
        if not lo <= 0 <= hi:
            continue
        fraction = -lo/(hi-lo) if hi > lo else F(0)
        paths, evidence = [], []
        for p, k, (a, b) in zip(pools, ks, ends):
            left = prices(p, radius, mode, k, a[2])
            right = prices(p, radius, mode, k, b[2])
            paths.append([u+fraction*(v-u) for u, v in zip(left, right)])
            evidence.append(dict(key, security_id=p.sid, side=p.side, capacity=k,
                                 t_lo=a[2], t_hi=b[2], weight_hi=fraction,
                                 close_usd=p.C, tail_price_usd=p.C+p.d*p.cap(radius)))
        accounts, _ = revalue(books, pools, radius, paths)
        check(difference(accounts, x, y) == 0, key, "zero witness")
        rows.extend(evidence)
        return "YES"
    return "UNKNOWN"


def solve(key, books, pools, archive, output):
    x, y = key["pair"].split("-")
    radius, mode = key["radius"], key["mode"]
    nx, ny = books[x].nav0, books[y].nav0
    base = 10000*(books[x].base/nx-books[y].base/ny)
    parts = [local(p, radius, mode, x, y, nx, ny) for p in pools]
    low, high = extremes(parts)
    lo, hi = [base+sum(v[0] for v in choice) for choice in (low, high)]
    independent = separate(books, pools, radius, mode)
    outer_lo = independent[x][0]-independent[y][1]
    outer_hi = independent[x][1]-independent[y][0]
    check(outer_lo <= lo <= hi <= outer_hi, key, "inclusion")
    if mode == "FULL_CAP" and radius == "0":
        check(outer_lo == lo == archive == hi == outer_hi, key, "zero control")

    # Прямой расчет по ценам всех первых q акций, без подстановки формулы края
    for edge, choice, target in (("LO", low, lo), ("HI", high, hi)):
        tag = dict(key, edge=edge)
        paths = [prices(p, radius, mode, k, t) for p, (_, k, t) in zip(pools, choice)]
        accounts, blocks = revalue(books, pools, radius, paths)
        check(difference(accounts, x, y) == target, tag, "edge NAV")
        for p, (value, k, t), block in zip(pools, choice, blocks):
            item = dict(tag, security_id=p.sid, side=p.side)
            output["witnesses"].append(dict(item, capacity=k, at_close=t, close_usd=p.C,
                                             tail_price_usd=p.C+p.d*p.cap(radius)))
            costs = {m: f["walk_usd"]+f["fee_usd"] for m, f in block.items()}
            check(10000*(costs[y]/ny-costs[x]/nx) == value, item, "edge contribution")
            for m, f in block.items():
                output["witness_fills"].append(dict(item, model=m, **f))
        output["accounts"].extend(dict(tag, **accounts[m]) for m in MODELS)
    zero = zero_case(key, books, pools, base, parts, low, high, output["zero"]) if lo <= 0 <= hi else "NO"
    return dict(key, archive_bp=archive, common_lo_bp=lo, common_hi_bp=hi,
                independent_lo_bp=outer_lo, independent_hi_bp=outer_hi,
                tighten_lo_bp=lo-outer_lo, tighten_hi_bp=outer_hi-hi,
                narrowing_bp=outer_hi-outer_lo-(hi-lo),
                **signs(archive, lo, hi, "common"), **signs(archive, outer_lo, outer_hi, "independent"),
                common_zero_attained=zero)


def thresholds(rows):
    for series in ("common", "independent"):
        for mode in MODES:
            band = [r for r in rows if r["mode"] == mode]
            check([r["radius"] for r in band] == list(RADII), series, "grid")
            for prev, cur in zip(band, band[1:]):
                check(cur[series+"_lo_bp"] <= prev[series+"_lo_bp"] and
                      cur[series+"_hi_bp"] >= prev[series+"_hi_bp"], series, "radius nesting")
            loss = next((r["radius"] for r in band if not r[series+"_strict"]), "NONE")
            opposite = next((r["radius"] for r in band if r[series+"_opposite"]), "NONE")
            yield dict(signal=band[0]["signal"], execution=band[0]["execution"], pair=band[0]["pair"],
                       mode=mode, series=series, first_loss=loss, first_opposite=opposite)
        for r in RADII:
            full, free = [row for row in rows if row["radius"] == r]
            check(free[series+"_lo_bp"] <= full[series+"_lo_bp"] and
                  free[series+"_hi_bp"] >= full[series+"_hi_bp"], (series, r), "capacity nesting")


def portfolio(signal, books, pools, control_accounts, output):
    controls = {r["model"]: r for r in control_accounts if (r["radius"], r["mode"]) == ("0", "FULL_CAP")}
    for pair in PAIRS:
        x, y = pair.split("-")
        results = []
        for r, mode in product(RADII, MODES):
            key = dict(signal=signal, execution=DATES[signal][0], pair=pair, radius=r, mode=mode)
            results.append(solve(key, books, pools, difference(controls, x, y), output))
        output["bounds"].extend(results)
        output["thresholds"].extend(thresholds(results))
