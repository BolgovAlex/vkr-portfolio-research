"""Парный рост относительно начала каждого окна"""

from decimal import Decimal, localcontext
from fractions import Fraction as Q
from math import prod

from archive import MODELS, PAIRS, WINDOWS, require


def sign(x):
    return int(x > 0) - int(x < 0)


def bp(ratio):
    require(ratio > 0, "nonpositive growth factor")
    with localcontext() as ctx:
        ctx.prec = max(80, len(str(ratio.denominator))+45)
        value = (Decimal(ratio.numerator)/Decimal(ratio.denominator)).ln()*10000
        require(sign(value) == sign(ratio-1), "log precision")
        return value


def ranking(factors):
    levels = sorted(set(factors.values()), reverse=True)
    return ">".join("=".join(m for m in MODELS if factors[m] == level) for level in levels)


def check_sum(values, target, label):
    with localcontext() as ctx:
        ctx.prec = 75
        require(abs(sum(values)-target) < Decimal("1e-55"), label)


def evaluate(cal, name):
    i, j = cal.windows[name]
    values = cal.nav
    header = dict(year=cal.year, window=name, start=cal.dates[i], end=cal.dates[j])
    factors = {m: values[m][j]/values[m][i] for m in MODELS}
    logs = {m: bp(x) for m, x in factors.items()}
    ratios = {}
    rows, proofs = [], []
    for pair in PAIRS:
        l, r = pair.split("-")
        ratio = ratios[pair] = factors[l]/factors[r]
        first, last = (values[l][k]-values[r][k] for k in (i, j))
        delta = last-first
        gap = bp(ratio)
        check_sum((logs[l], logs[r].copy_negate()), gap, "log difference")
        rows.append(header | dict(pair=pair, left_growth_bp=logs[l], right_growth_bp=logs[r],
                                  diff_bp=gap, start_gap_usd=first, end_gap_usd=last,
                                  change_gap_usd=delta))
        proofs.append(header | dict(pair=pair, transitions=j-i, left_factor=factors[l],
                                    right_factor=factors[r], ratio=ratio, growth_sign=sign(ratio-1),
                                    start_gap_sign=sign(first), end_gap_sign=sign(last),
                                    change_gap_sign=sign(delta)))
    require(ratios["B-H"]*ratios["H-M"] == ratios["B-M"], "pair product")
    order = header | dict(transitions=j-i, growth_order=ranking(factors),
                          end_nav_order=ranking({m: values[m][j] for m in MODELS}),
                          change_usd_order=ranking({m: values[m][j]-values[m][i] for m in MODELS}))
    return rows, proofs, order


def interaction(a, b):
    if a == 1 and b == 1:
        return "BOTH_ZERO"
    if a == 1 or b == 1:
        return "ONE_ZERO"
    if (a-1)*(b-1) > 0:
        return "REINFORCE"
    if a*b == 1:
        return "EXACT_CANCEL"
    return "PARTIAL_OFFSET"


def bridge(year, pair, screen, proofs):
    q = {r["window"]: r["ratio"] for r in proofs if r["pair"] == pair}
    row = {r["window"]: r for r in screen if r["pair"] == pair}
    components = ("0", "CORE", "12")
    for whole, parts in (("CORE", [str(n) for n in range(1, 12)]), ("YEAR", components)):
        require(prod(q[n] for n in parts) == q[whole], f"ratio {whole}")
        require(sum(row[n]["change_gap_usd"] for n in parts) == row[whole]["change_gap_usd"],
                f"USD {whole}")
        for field in ("left_growth_bp", "right_growth_bp", "diff_bp"):
            check_sum((row[n][field] for n in parts), row[whole][field], f"log {whole}")
    result = dict(year=year, pair=pair, start=row["YEAR"]["start"], end=row["YEAR"]["end"])
    for name, window in zip(("opening", "core", "tail", "year"), (*components, "YEAR")):
        result[name+"_ratio"] = q[window]
        result[name+"_sign"] = sign(q[window]-1)
        result[name+"_bp"] = row[window]["diff_bp"]
        result[name+"_change_usd"] = row[window]["change_gap_usd"]
    edges = q["0"]*q["12"]
    result.update(
        edges_ratio=edges, edges_bp=bp(edges),
        edges_change_usd=row["0"]["change_gap_usd"]+row["12"]["change_gap_usd"],
        edge_interaction=interaction(q["0"], q["12"]),
        core_edges_interaction=interaction(q["CORE"], edges),
        without_opening_sign=sign(q["CORE"]*q["12"]-1),
        without_tail_sign=sign(q["0"]*q["CORE"]-1),
        same_sign=int(sign(q["YEAR"]-1) == sign(q["CORE"]-1)),
        start_gap_usd=row["YEAR"]["start_gap_usd"], end_gap_usd=row["YEAR"]["end_gap_usd"])
    return result


def windows(cal):
    screen, proofs, orders = [], [], []
    for name in WINDOWS:
        s, p, o = evaluate(cal, name)
        screen.extend(s)
        proofs.extend(p)
        orders.append(o)
    contributions = [bridge(cal.year, p, screen, proofs) for p in PAIRS]
    return screen, proofs, orders, contributions
