"""Arithmetic of the fixed law. Missing paths keep their original mass."""
from decimal import Decimal as D, localcontext
from fractions import Fraction as F

from gate import MASS, NAMES, Stop, equal

ALPHA = F(19, 20)
TAIL = 1 - ALPHA
CAPITAL = F(100000)
LIMITS = {"p10": 10000, "p25": 25000}
MEASURES = ("var95_usd", "es95_usd", "mean_loss_usd", "expected_log_nav", "log_growth_bp")


def decimal(x):
    return D(x.numerator)/D(x.denominator)


def text(x):
    if x is None:
        return ""
    if isinstance(x, D):
        return format(x, "f")
    if isinstance(x, F):
        return str(x)
    return x


def money(q):
    """Finite decimal if exact. Preserve a repeating mean as a ratio."""
    if q is None:
        return ""
    with localcontext() as ctx:
        ctx.prec = 60
        d = decimal(q)
        return format(d, "f") if F(d) == q else str(q)


def tail(loss, weights):
    equal("complete discrete law", F(1), sum(weights, F(0)))
    equal("one positive weight per loss", True, len(loss) == len(weights) and min(weights) > 0)
    cumulative = F(0)
    for q in sorted(set(loss)):
        cumulative += sum(p for x, p in zip(loss, weights) if x == q)
        if cumulative >= ALPHA:
            break
    es = q + sum(p*max(0, x-q) for x, p in zip(loss, weights))/TAIL
    above = sum((p for x, p in zip(loss, weights) if x > q), F(0))
    at = sum(p for x, p in zip(loss, weights) if x == q)
    # With ties, split the part used at the quantile in proportion to original masses.
    used = [p if x > q else p*(TAIL-above)/at if x == q else F(0)
            for x, p in zip(loss, weights)]
    equal("tail total", TAIL, sum(used))
    equal("tail allocation", True, all(0 <= u <= p for u, p in zip(used, weights)))
    equal("tail mean", es, sum(x*u for x, u in zip(loss, used))/TAIL)
    return q, es, used


def outcome(paths):
    equal("original labels and mass", list(MASS.items()), [(x["scenario"], x["weight"]) for x in paths])
    equal("weighted role", True, all(x["kind"] == "weighted" for x in paths))
    equal("no mixed policy", 1, len({r["policy"] for r in paths}))
    known = []
    for r in paths:
        if r["status"] == "PASS":
            equal("positive NAV", True, F(r["nav_usd"]) > 0)
            known.append((CAPITAL-F(r["nav_usd"]), F(r["weight"])))
        else:
            equal("missing means no NAV", ("UNKNOWN", None), (r["status"], r["nav_usd"]))
    mass = sum((p for x, p in known), F(0))
    values = dict(known_mass=mass, unknown_mass=1-mass, **dict.fromkeys(MEASURES))
    for k, cut in LIMITS.items():
        low = sum((p for x, p in known if x > cut), F(0))
        values[k+"_low"], values[k+"_high"] = low, low+1-mass
    if mass < 1:
        return values, [None]*len(paths)
    losses, weights = zip(*known)
    q, es, use = tail(losses, weights)
    with localcontext() as ctx:
        ctx.prec = 60
        elog = sum(decimal(p)*decimal(CAPITAL-x).ln() for x, p in known)
        growth = (elog-decimal(CAPITAL).ln())*10000
    values.update(var95_usd=q, es95_usd=es, mean_loss_usd=sum(p*x for x, p in known),
                  expected_log_nav=elog, log_growth_bp=growth)
    return values, use


def difference(a, b, joint):
    values = dict(known_mass=joint, unknown_mass=1-joint)
    with localcontext() as ctx:
        ctx.prec = 60
        for k in MEASURES:
            values[k] = a[k]-b[k] if joint == 1 else None
    for k in LIMITS:
        values[k+"_low"] = a[k+"_low"]-b[k+"_high"]
        values[k+"_high"] = a[k+"_high"]-b[k+"_low"]
    return values


def compare_risk(key, stats, m2, m04=None):
    if stats["unknown_mass"]:
        equal(key+".risk", None, m2)
        return
    for name in ("var95_usd", "es95_usd"):
        other = "VaR95_USD" if name == "var95_usd" else "ES95_USD"
        equal(key+"."+other, stats[name], F(m2[other]))
    equal(key+".P_gt_25000", stats["p25_low"], F(m2["P_gt_25000"]))
    for col, orig in (("expected_log_nav", "expected_log_NAV"), ("log_growth_bp", "log_growth_bp")):
        if abs(stats[col]-D(m2[orig])) > D("1e-49"):
            raise Stop(key+"."+col, stats[col], m2[orig])
    if m04 is not None:
        equal(key+".unknown", F(0), F(m04["unknown_mass"]))
        v = m04["var_es"]["19/20"]
        for field in ("var", "es"):
            equal(key+".M04."+field, stats[field+"95_usd"], F(v[field+"_usd"]))
        for name, cut in LIMITS.items():
            ob = m04["exceedance"][str(cut)]
            for side in ("low", "high"):
                equal(key+".M04."+name+"."+side, stats[name+"_"+side],
                      F(ob["lower" if side == "low" else "upper"]))


def evaluate(evidence, a, m):
    laws = {p: [r for r in evidence["paths"] if r["policy"] == p] for p in NAMES}
    stats, used, pairs = {}, {}, []
    for p in NAMES:
        stats[p], used[p] = outcome(laws[p])
        compare_risk(p, stats[p], m["risk"]["standalone"][p],
                     a["tails"][NAMES[p]] if p != "M" else None)
    for key in ("H-M", "B-M", "B-H"):
        x, y = key[0], key[-1]
        joint = F(0)
        for u, v in zip(laws[x], laws[y]):
            equal(key+".alignment", (u["scenario"], u["weight"]), (v["scenario"], v["weight"]))
            ok = u["status"] == v["status"] == "PASS"
            if ok:
                joint += F(u["weight"])
            pairs.append(dict(key=key, scenario=u["scenario"], weight=u["weight"],
                              loss_diff_usd=money(F(v["nav_usd"])-F(u["nav_usd"])) if ok else "",
                              numerator=int(ok), denominator=1, status="PASS" if ok else "UNKNOWN",
                              reason="aligned_terminal_summaries" if ok else "missing_weighted_M",
                              source="paths.csv/"+x+","+y+"/"+u["scenario"]))
        stats[key] = difference(stats[x], stats[y], joint)
        compare_risk(key, stats[key], m["risk"]["pairs"][key])
    equal("primary", stats["H-M"]["var95_usd"], m["risk"]["primary_H_minus_M_USD"])
    metrics = []
    for key, block in stats.items():
        known = block["known_mass"] == 1
        source = ("S09_M2/result.json#risk/"+("pairs/" if "-" in key else "standalone/")+key)
        metrics.append(dict(key=key, status="PASS" if known else "UNKNOWN",
                            numerator=3 if known else 0, denominator=3,
                            reason="full_original_mass" if known else "M_identity_STOP_no_weighted_M",
                            source=source,
                            **{k: money(x) if k.endswith("_usd") else text(x) for k, x in block.items()}))
    return metrics, pairs, used
