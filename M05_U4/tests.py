"""Additional boundary and fixed-right controls. All amounts are rational USD."""
from fractions import Fraction as F
from itertools import product
from pathlib import Path
import json
import sys
import solve as s

A, B, C = s.DAYS
D, Z, E, check = s.D, F(0), s.EPS, s.check
MICRO = F(1, 10**6)


def evaluate(rows, fixed, rights, day, family, q, d):
    return s.witness(rows, fixed | rights, day, family, q, d, {})


def boundaries(rows, fixed, report):
    check(len(report["clauses"]) == 10 and not report["mixed"], "conjecture")
    checks = []
    zeros = dict.fromkeys(report["keys"], Z)
    singles = {next(iter(c["limits"])) for c in report["clauses"] if len(c["limits"]) == 1}
    check(len(singles) == 9 and report["minimum"]["sets"] == [tuple(sorted(singles))], "minimal nine")
    check(s.assess(rows, report, zeros)[0], "no added rights")
    for clause in report["clauses"]:
        x = clause["limits"]
        v = zeros | x
        w = clause["witness"]
        check(w["K"] == w["M"] and w["p_gt"] <= s.TAIL < w["p_ge"], "equality")
        check([c for c in report["clauses"] if s.leq(c["limits"], v)] == [clause], "necessity")
        for h in x:
            less = v | {h: x[h] - MICRO}
            check(s.assess(rows, report, less)[0], "one micro below")
            # Open endpoint: at least one coordinate of this minimal vector is unattainable.
            check(all(any(v[j] < t or (h == j and v[j] == t) for j, t in c["limits"].items())
                      for c in report["clauses"]), "open endpoint")
        above = {h: t + MICRO for h, t in x.items()}
        test = evaluate(rows, fixed, above, w["day"], w["family"], w["q"], w["delta"])
        check(test["difference"] < 0, "one micro above")
        checks.append(dict(thresholds=x, at=w["difference"], above=test["difference"]))
    route = dict.fromkeys(singles, Z)
    check(s.assess(rows, report, route)[0], "nine")
    for h in singles:
        check(not s.assess(rows, report, {j: Z for j in singles if j != h})[0], "eight")
    return checks, dict(fixed=route)


def nine_margin(rows, fixed, report):
    # Recompute the size, not just the sign, of the guarantee after nine zeros.
    selected, = report["minimum"]["sets"]
    extra = {h: D for h in report["keys"] if h not in selected}
    corner = fixed | extra
    best = None
    tested = 0
    for day, family in product(s.DAYS, s.FAMILIES):
        books = s.law(rows, day, family, corner)
        for q in s.q_samples():
            knots = {x for book in books for seg in s.k_segments(book, q) for x in seg[:2]}
            for d in sorted(knots):
                w = s.witness(rows, fixed, day, family, q, d, extra)
                tested += 1
                if best is None or w["difference"] < best["difference"]:
                    best = w
    check(best["difference"] == F("31.430120"), "nine-zero margin")
    return dict(tested=tested, witness=best)

def b_example(rows, fixed, report):
    i, j = (rows[f"{B}/0/markowitz/pair_{mask}"].h for mask in ("12", "34"))
    all_zero = dict.fromkeys(report["keys"], Z)
    cases = []
    for a, b, answer in ((D, Z, "543.278966"), (Z, F("1247.653980"), "1577.785732"),
                         (D, F("1247.653980"), "-47.921287"),
                         (F("2256.036189"), F("543.278966"), "0")):
        v = {i: a, j: b}
        w = s.witness(rows, fixed, B, "series", F(27, 200), -E, v)
        check(w["difference"] == F(answer), "paired masks")
        check(s.assess(rows, report, all_zero | v)[0] == (F(answer) > 0), "universal sign")
        cases.append(w)
    # Both raised atoms are above k, but only the last case puts > 1% at or above k.
    tails = []
    for q in (Z, F(1, 20), F(9, 100), F(27, 200)):
        w = s.witness(rows, fixed, B, "series", q, -E, cases[2]["rights"])
        check(w["p_ge"] == q/9 and (w["difference"] > 0) == (q <= F(9, 100)), "tail")
        tails.append(w)
    return dict(paired=cases, masses=tails)


def dependence(rows, fixed, report):
    # All Kelly residuals in C move by one t, as does only the indicated Markowitz atom.
    limit = F("446.996913")
    h = rows[f"{C}/0/markowitz/pair_12"].h
    free = {r.h for r in rows.values() if r.key.startswith(C) and "/kelly/" in r.key}
    check(len(free) == 15 and not free & fixed.keys(), "shared parameter domain")
    w = next(c["witness"] for c in report["clauses"] if c["limits"] == {h: limit})
    check(w["difference"] == 0, "unattainable corner")
    worst = None
    for family, q, d in product(s.FAMILIES, s.q_samples(), (-E, Z, E)):
        base = evaluate(rows, fixed, {}, C, family, q, d)
        for t in (limit/2, limit):
            actual = evaluate(rows, fixed, dict.fromkeys(free | {h}, t), C, family, q, d)
            check(actual["K"] == base["K"] + t and base["M"] <= actual["M"] <= base["M"] + t,
                  "common t")
            check(actual["difference"] >= base["difference"] > 0, "dependent sign")
            if worst is None or actual["difference"] < worst["difference"]:
                worst = dict(actual, t=t)
    return dict(unattainable=w, dependent_min_sample=worst)


def substitution(rows, fixed):
    def make(items):
        return {rows[key].h: value for key, value in items.items()}

    # Synthetic fixed amounts. All other free Markowitz coordinates have upper bound 0.
    def substitute(amounts):
        upper = {r.h: Z for r in rows.values() if "/markowitz/" in r.key and
                 r.h not in fixed and r.h not in amounts}
        spec = dict(fixed=amounts, upper=upper)
        outcome = s.request(rows, fixed, json.loads(s.render(spec)))
        return spec, outcome

    changes = make({f"{A}/1/kelly/pair_24": F(2674593937, 500000),
                    f"{A}/2/kelly/pair_24": F(3573201583, 500000),
                    f"{A}/1/markowitz/pair_24": F(1237679521, 200000)})
    spec, outcome = substitute(changes)
    check(not outcome["strictly_positive"], "interior")
    check(abs(outcome["counterexample"]["delta"]) < E, "missed switch")
    for d, minimum in ((-E, F(88, 3125)), (E, F(28279, 12500))):
        edges = [evaluate(rows, fixed, changes, day, f, q, d)["difference"]
                 for day, f, q in product(s.DAYS, s.FAMILIES, s.q_samples())]
        check(min(edges) == minimum > 0, "endpoints")
    knots = [-E, F(-25, 3908), Z, F(25, 115616), E]
    gaps = [evaluate(rows, fixed, changes, A, "separated", F(1), d)["difference"] for d in knots]
    check(gaps == [F(88, 3125), Z, F(-1, 20), Z, F(28279, 12500)], "roots")

    over = make({f"{A}/0/kelly/base": F(500), f"{A}/0/markowitz/base": F(3000)})
    clipped = {h: min(v, D) for h, v in over.items()}
    contrast = []
    for v in (over, clipped):
        gap = evaluate(rows, fixed, v, A, "series", Z, Z)["difference"]
        _, calc = substitute(v)
        contrast.append([gap, calc["strictly_positive"]])
    check(contrast == [[F(-24046909, 62500), False], [F(15564599, 50000), True]], "D clipping")
    masks = ("base", "pair_24", "pair_34")
    shared = {rows[f"{C}/0/markowitz/{a}"].h for a in masks}
    check(len(shared) == 1, "same digest")
    same = {shared.pop(): F(4000)}
    same.update(make({f"{C}/0/kelly/{a}": F(100) for a in masks}))
    check(not substitute(same)[1]["strictly_positive"], "repeated")
    records = []
    for f, q, mass in (("series", Z, F(1, 9)), ("series", F(1), F(1, 18)),
                       ("separated", F(1), F(1, 18)), ("series", F(1, 2), F(1, 12))):
        v = evaluate(rows, fixed, same, C, f, q, Z)
        _, pool = s.law(rows, C, f, fixed | same)
        tied = sum(p for r, p in zip(pool, s.masses(q)) if r.value(Z) == v["M"])
        check(v["M"] == F("7784.186257") and tied == mass, "mass of ties")
        records.append(dict(q=q, family=f, M=v["M"], mass=tied))
    return dict(interior=dict(fixed=changes, deltas=knots, gaps=gaps), no_clipping=contrast,
                repeated=dict(fixed=same, checks=records)), spec


def projection_tests():
    needs = [("x", F(1), F(1)), ("y", F(1), F(-1))]
    limits, delta, extra = s.project(-E, E, needs, {"x", "y"})
    check(limits == {"x": 1-E, "y": 1-E} and delta is None, "opposite slopes")
    check(extra == [dict(coeff={"x": 1, "y": 1}, rhs=2)], "mixed facet")
    for x, y in product((1-E, F(1), 1+E), repeat=2):
        check((s.restrict(-E, E, needs, {"x": x, "y": y}) is not None) == (x+y >= 2), "projection")
    return dict(limits=limits, extra=extra)


def rejected(rows, fixed, report):
    def reject(f, *args):
        try:
            f(*args)
        except (ValueError, ZeroDivisionError):
            return 1
        raise AssertionError("invalid input accepted")

    h = next(iter(report["keys"]))
    trials = [{"upper": {h: "2303.957477"}}, {"upper": {h: "-1"}}, {"fixed": {h: -1}},
              {"fixed": {h: 0.1}}, {"fixed": {h: "1"}, "upper": {h: "2"}},
              {"fixed": {next(iter(fixed)): "0.01"}}, {"fixed": {"alien": 1}}, {"caps": {}}]
    n = sum(reject(s.request, rows, fixed, obj) for obj in trials)
    n += reject(s.unique, [(h, "1"), (h, "2")])
    return n


def main():
    if not __debug__ or sys.argv[1:] not in (["--check"], ["--emit"]):
        raise SystemExit("use --check or --emit without -O")
    rows, fixed = s.archive(s.pinned())
    report = s.derive(rows, fixed)
    report["minimum"] = s.zero_checks(rows, report)
    check(s.render(report) == (s.HERE / "result.json").read_bytes(), "result.json")
    edges, nine = boundaries(rows, fixed, report)
    synthetic, example = substitution(rows, fixed)
    evidence = dict(nine_margin=nine_margin(rows, fixed, report), boundaries=edges, B=b_example(rows, fixed, report),
                    dependent=dependence(rows, fixed, report), synthetic=synthetic,
                    projection=projection_tests(), rejected=rejected(rows, fixed, report))
    for name, result in (("nine.json", nine), ("interior.json", example), ("checks.json", evidence)):
        p = s.HERE / name
        raw = s.render(result)
        if sys.argv[1] == "--emit":
            with p.open("xb") as file:
                file.write(raw)
        else:
            check(raw == p.read_bytes(), name)
    check(s.request(rows, fixed, json.loads(s.render(nine)))["strictly_positive"], "fixed nine")
    print("PASS boundaries, mass, B, dependence, minimum, interior, fixed > D, ties, mixed facet")
    print("rejected invalid requests:", evidence["rejected"])


if __name__ == "__main__":
    main()
