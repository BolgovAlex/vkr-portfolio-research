"""M05-U1. Exact signed-error curves and certificates on archived aggregates."""
import argparse
from fractions import Fraction as Q
from functools import cache
import gzip
from hashlib import sha1, sha256
from itertools import combinations, pairwise, product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CAPS = "research/algorithm_growth/annual_joint_caps/"
PIN = "1e1bcee190d644e273cdf79cacd0f1af94181e25d3f13c811ae9070ab7be0a9f"
METHODS = ("kelly", "markowitz")
DATES = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}
MODES = (1, 4, 4)
LIMIT, TAIL = Q(10000), Q(1, 100)
LAWS = tuple(product(FAMILIES, DATES, METHODS))
ZERO, ONE = Q(0), Q(1)


def require(ok, label):
    if not ok:
        raise ValueError(label)


def inputs():
    manifest = (HERE / "inputs.json").read_bytes()
    require(sha256(manifest).hexdigest() == PIN, "inputs.json")
    require(sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest() ==
            "55468bfde92af593536609d1d2730fee2adfb5d2145d8613cb33d04180fb355c", "protocol")
    data = {}
    for entry in json.loads(manifest):
        path, rev = entry["path"], entry["revision"]
        if path.startswith(CAPS):
            raw = (ROOT / path).read_bytes()
        else:
            local = ROOT.parent / ("hq" if path.endswith(".py") else "r9") / Path(path).name
            raw = local.read_bytes() if local.is_file() else subprocess.check_output(
                ["git", "show", rev + ":" + path], cwd=ROOT, env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
        require(sha256(raw).hexdigest() == entry["sha256"], path)
        require(sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == entry["blob"], path)
        data[path.removeprefix(CAPS)] = raw
    return data


def baseline(data):
    for name in ("assess.py", "assess_transfer.py"):
        subprocess.run([sys.executable, "-B", name, "--check"], cwd=ROOT / CAPS, check=True)
    with tempfile.TemporaryDirectory() as work:
        probe = Path(work) / "probe_m05.py"
        probe.write_bytes(data["research/hq_reviews/r9/probe_m05.py"])
        subprocess.run([sys.executable, "-B", str(probe), "."], cwd=ROOT / CAPS, check=True)


def extract(data):
    plan = json.loads(data["protocol.json"])
    transfer = json.loads(data["transfer/protocol.json"])
    require(plan["families"] == FAMILIES and plan["regimes"] == [0, 1, 2], "law")
    require(plan["profiles"]["conservative"] == {"confidence": "99/100", "loss_limit_usd": LIMIT},
            "limit")
    runs = json.loads(gzip.decompress(data["transfer/paths.json.gz"]))
    require(set(runs) == set(transfer["calendars"]) == set(DATES[:2]), "early calendars")
    runs[plan["origin"]] = json.loads(gzip.decompress(data["paths.json.gz"]))
    require(set(runs) == set(DATES), "dates")
    lines = {}
    for date, method in product(DATES, METHODS):
        reports = runs[date]
        require([r["mode"] for r in reports] == plan["regimes"], date)
        for report in reports:
            mode = report["mode"]
            require(Q(report["market"]["weight"]) == Q(MODES[mode], 9), date)
            books = report["results"][f"conservative/{method}/20"]
            require(books.keys() == plan["access"].keys(), date)
            for mask, book in books.items():
                key = f"{method}/{date}/{mode}/{mask}"
                loss, equity = Q(book["loss_usd"]), Q(book["retained_equity_usd"])
                require(book["complete"] and book["stop"] is None and book["marks"] == 253, key)
                require(equity >= 0 and loss + Q(book["nav_usd"]) == plan["initial_usd"] == 100000, key)
                require(Q(book["maximum_target_share"]) <= Q(1, 5), key)
                lines[key] = (loss + equity / 5, 4 * equity / 5)
    require(len(lines) == 90, "support")
    return lines


def q_partition():
    # A mixed tail is always heavier than 1%. Only pure tails can switch.
    def sums(weights):
        values = {0}
        for w in weights:
            values |= {v + w for v in values}
        return values - {0}

    up = {18 * TAIL / n for n in sums(MODES * 2)}
    down = {1 - 9 * TAIL / n for n in sums(MODES)}
    cuts = sorted(up | down | {ZERO, ONE})
    for left, right in pairwise(cuts):
        yield left, right, ("[" if left in down or left == 0 else "(") + (
            "]" if right in up or right == 1 else ")")


def weights(family, date, method, q):
    shares = {"base": 1 - q, **{mask: q / 2 for mask in FAMILIES[family]}}
    return {f"{method}/{date}/{mode}/{mask}": Q(w, 9) * s
            for mode, w in enumerate(MODES) for mask, s in shares.items() if s}


def inside(x, left, right, braces):
    return (x > left or x == left and braces[0] == "[") and (
        x < right or x == right and braces[1] == "]")


def put(pieces, end, row):
    if pieces and pieces[-1][1] == row:
        pieces.pop()
    pieces.append((end, row))


def active(curve, x):
    return next(row for end, row in curve if x <= end)


def segments(curve):
    start = -ONE
    for end, row in curve:
        yield start, end, row
        start = end


class Model:
    def __init__(self, rows):
        self.rows = rows

    def value(self, row, x):
        a, b = self.rows[row]
        return a + b * x

    def at(self, curve, x):
        return self.value(active(curve, x), x)

    def cut(self, i, j):
        a, b = self.rows[i]
        c, d = self.rows[j]
        return (c - a) / (b - d) if b != d else None

    @cache
    def order(self, ids, rank):
        # Descending order statistic, including multiplicities. Empty = -infinity.
        if rank > len(ids):
            return ()
        cuts = {-ONE, ONE}
        for i, j in combinations(sorted(set(ids)), 2):
            x = self.cut(i, j)
            if x is not None and -1 < x < 1:
                cuts.add(x)
        pieces = []
        for l, r in pairwise(sorted(cuts)):
            mid = (l + r) / 2
            row = sorted(ids, key=lambda i: (-self.value(i, mid), i))[rank - 1]
            put(pieces, r, row)
        return tuple(pieces)

    @cache
    def maximum(self, curves):
        curves = [c for c in curves if c]
        require(curves, "empty support")
        cuts = {-ONE} | {x for c in curves for x, _ in c}
        pieces = []
        for l, r in pairwise(sorted(cuts)):
            ids = sorted({active(curve, (l + r) / 2) for curve in curves})
            sub = {l, r}
            for i, j in combinations(ids, 2):
                x = self.cut(i, j)
                if x is not None and l < x < r:
                    sub.add(x)
            for u, v in pairwise(sorted(sub)):
                put(pieces, v, max(ids, key=lambda i: self.value(i, (u + v) / 2)))
        return tuple(pieces)

    def law(self, family, date, method, q):
        def group(masks, share, denom):
            if not share:
                return ()
            ids = tuple(f"{method}/{date}/{k}/{s}" for k, w in enumerate(MODES)
                        for s in masks for _ in range(w))
            return self.order(ids, (TAIL * denom) // share + 1)

        return self.maximum((group(["base"], 1 - q, 9), group(FAMILIES[family], q, 18)))

    def table(self, q):
        out = {k: self.law(*k, q) for k in LAWS}
        for f, c in product(FAMILIES, DATES):
            out[f, c, "joint"] = self.maximum(tuple(out[f, c, m] for m in METHODS))
        for f, m in product(FAMILIES, (*METHODS, "joint")):
            out[f, "all", m] = self.maximum(tuple(out[f, c, m] for c in DATES))
        for c, m in product((*DATES, "all"), (*METHODS, "joint")):
            out["both", c, m] = self.maximum(tuple(out[f, c, m] for f in FAMILIES))
        return {"/".join(k): v for k, v in out.items()}

    def last(self, curve):
        if self.at(curve, ZERO) > LIMIT:
            return None
        for l, r, row in segments(curve):
            if r > 0 and self.value(row, r) > LIMIT:
                a, b = self.rows[row]
                x = (LIMIT - a) / b
                require(max(l, 0) <= x < r and self.at(curve, x) == LIMIT, "threshold")
                return x
        return ONE

    def difference_support(self, old, new, sign):
        # sign = +1 at a pair threshold, -1 at a base threshold.
        knots = sorted({-ONE} | {x for x, _ in old + new})
        diff = {x: sign * (self.at(new, x) - self.at(old, x)) for x in knots}
        require(min(diff.values()) >= 0, "wrong jump direction")
        runs = []
        for l, r in pairwise(knots):
            if diff[l] or diff[r]:
                if runs and runs[-1][1] == l and diff[l]:
                    l = runs.pop()[0]
                runs.append((l, r, ("[" if diff[l] else "(") + ("]" if diff[r] else ")")))
        return runs

    def witness(self, law, q, eps, d):
        masses = weights(*law, q)
        require(sum(masses.values()) == 1, law)
        values = {i: self.value(i, eps) for i in masses}
        v = self.at(self.law(*law, q), eps)
        gt = sum((p for i, p in masses.items() if values[i] > v), ZERO)
        ge = sum((p for i, p in masses.items() if values[i] >= v), ZERO)
        failure = sum((p for i, p in masses.items() if values[i] + d > LIMIT), ZERO)
        require(gt <= TAIL < ge and (failure > TAIL) == (v + d > LIMIT), (law, q, eps))
        return {"law": "/".join(law), "q": q, "delta": eps, "D": d, "v_before_D": v,
                "at_v": sorted(i for i in values if values[i] == v),
                "p_gt_v": gt, "p_ge_v": ge, "p_fail": failure}

    def query(self, q, eps, d):
        require(0 <= q <= 1 and 0 <= eps <= 1 and d >= 0, "q, epsilon, D")
        table = self.table(q)
        pairs = {}
        for f, c in product(FAMILIES, DATES):
            k, m = (table[f"{f}/{c}/{method}"] for method in METHODS)
            pairs[f"{f}/{c}"] = [self.at(k, x) - self.at(m, x) for x in (-eps, eps)]
        return {
            "bounds": {key: {"lower": self.at(curve, -eps), "upper": self.at(curve, eps) + d,
                             "slack_before_D": LIMIT - self.at(curve, eps),
                             "pass": self.at(curve, eps) + d <= LIMIT}
                       for key, curve in table.items()},
            "kelly_minus_markowitz_at_signed_endpoints": pairs,
            "adverse": [self.witness(law, q, eps, d) for law in LAWS],
            "favorable": [self.witness(law, q, -eps, ZERO) for law in LAWS],
        }


def build(model):
    index, cells = {}, []
    for left, right, closure in q_partition():
        mapping = {}
        for key, curve in model.table((left + right) / 2).items():
            mapping[key] = index.setdefault(curve, len(index))
        if cells and cells[-1][-1] == mapping:
            start, _, old, _ = cells.pop()
            left, closure = start, old[0] + closure[1]
        cells.append((left, right, closure, mapping))

    curves = list(index)
    thresholds = [model.last(curve) for curve in curves]
    robust = {key: index[curve] for key, curve in model.table(Q(1, 2)).items()}
    for key, idx in robust.items():
        f, c, m = key.split("/")
        allowed = {i for law in LAWS if all(x == y or x in ("both", "all", "joint")
                                             for x, y in zip((f, c, m), law))
                   for i in weights(*law, Q(1, 2))}
        # A linear inequality on a closed segment follows from its two endpoints.
        for l, r, row in segments(curves[idx]):
            require(row in allowed, key)
            for x in (l, r):
                require(max(model.value(i, x) for i in allowed) == model.value(row, x), key)
    jumps = []
    for (_, q, bracket, old), (start, _, right_bracket, new) in pairwise(cells):
        left_owns = bracket[1] == "]"
        require(q == start and left_owns != (right_bracket[0] == "["), q)
        changes = {}
        for key, a in old.items():
            b = new[key]
            if a != b:
                support = model.difference_support(curves[a], curves[b], 1 if left_owns else -1)
                if support:
                    changes[key] = support
        if changes:
            jumps.append({"q": q, "at": "left" if left_owns else "right", "where": changes})

    certificates = []
    for idx, (curve, x) in enumerate(zip(curves, thresholds)):
        # Pick an attaining law at the D=0 frontier for every distinct curve.
        lo, hi, _, mapping = next(cell for cell in cells if idx in cell[-1].values())
        q = (lo + hi) / 2
        group = next(key for key, number in mapping.items() if number == idx)
        eps = x if x is not None else ZERO
        v = model.at(curve, eps)
        law = next(law for law in LAWS if all(k in ("both", "all", "joint") or k == t
                   for k, t in zip(group.split("/"), law)) and model.at(model.law(*law, q), eps) == v)
        d = LIMIT - v
        fail = model.witness(law, q, eps, d + Q(1, 100) if d >= 0 else ZERO)
        require(fail["p_fail"] > TAIL, "strict failure")
        if d >= 0:
            require(model.witness(law, q, eps, d)["p_fail"] <= TAIL, "boundary")
        certificates.append({"group": group, "slack": d, "violation": fail})

    checks = []
    for m in METHODS:
        law = ("separated", DATES[1], m)
        for q in (Q(9, 50), Q(180001, 1000000), Q(1, 2)):
            for x in (ZERO, TAIL):
                case = model.witness(law, q, x, ZERO)
                if q == Q(9, 50):
                    require(case["p_gt_v"] == TAIL, "strict 9/50")
                else:
                    require(case["at_v"] == [f"{m}/{DATES[1]}/0/pair_24"], "pair_24")
                checks.append(case)
    return {"rows": model.rows, "curves": curves, "thresholds": thresholds, "cells": cells,
            "robust": robust, "jumps": jumps, "certificates": certificates, "controls": checks}


def encode(data):
    return json.dumps(data, default=str, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def render(result):
    # One record per line, preserving exact fractions as strings.
    parts = []
    for name, obj in sorted(result.items()):
        if isinstance(obj, list):
            block = "[\n" + ",\n".join(map(encode, obj)) + "\n]"
        else:
            block = json.dumps(obj, default=str, sort_keys=True, indent=2)
        parts.append(encode(name) + ": " + block)
    return ("{\n" + ",\n".join(parts) + "\n}\n").encode()


def examples(model, result):
    half, edge, step = Q(1, 2), Q(9, 50), Q(1, 1000000)
    law = ("separated", DATES[1], "kelly")
    # At exactly 1% tail weight an individual loss above the limit is allowed.
    for q, risk, p in ((edge, "8627.846684", TAIL), (edge + step, "10342.397781", (edge + step) / 18)):
        w = model.witness(law, q, ZERO, Q(1000))
        cap = model.query(q, ZERO, Q(1000))["bounds"]["both/all/joint"]
        require(w["p_fail"] == p and cap["upper"] == Q(risk) and cap["pass"] == (q == edge), q)
    # Check cents, a closed boundary and an empty slice without any rounding of VaR.
    for d, p in (("590.65", ZERO), ("590.659979", ZERO), ("590.66", Q(1, 36))):
        w = model.witness(law, half, TAIL, Q(d))
        require(w["p_fail"] == p and w["v_before_D"] == Q("9409.340021"), d)
    require(model.witness(law, half, Q(1, 10), ZERO)["v_before_D"] == Q("10011.820181"), "empty")
    # Non-concave slack at a fixed q. Inspect both slopes and the tied value.
    curve = model.table(Q(1, 25))["series/all/markowitz"]
    pivot = Q(833677351, 2057504000)
    cases = [(Q(2, 5), Q(1, 450), "8654.370394"), (pivot, ZERO, None),
             (Q(41, 100), Q(2, 225), "8738.066118")]
    for x, p, expected in cases:
        w = model.witness(("series", DATES[1], "markowitz"), Q(1, 25), x, ZERO)
        require(w["p_gt_v"] == p and w["p_ge_v"] == Q(1, 90), x)
        require(model.at(curve, x) == w["v_before_D"] < LIMIT, x)
        if expected is None:
            require(len(w["at_v"]) == 2, "tie")
        else:
            require(w["v_before_D"] == Q(expected), "fixed q")
    left = model.rows[active(curve, Q(2, 5))][1]
    right = model.rows[active(curve, Q(41, 100))][1]
    require(left == Q("12329.288") and right == Q("4099.272") < left, "slope")
    # D is uniform in each of these paired comparisons.
    pairs = model.query(half, TAIL, Q(100))["kelly_minus_markowitz_at_signed_endpoints"]
    require(pairs["separated/2018-04-30"] == [Q("1313.241798"), Q("1365.892998")], "pair")
    # At each switch, both adjacent atoms must realize the same loss.
    for curve in result["curves"]:
        for (x, i), (_, j) in pairwise(curve):
            require(model.value(i, x) == model.value(j, x), (i, j, x))
    print("OK: 9/50, USD 1000, cents, empty slice, fixed-q nonconcavity, pairs and switches")


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--emit", action="store_true", help="write the exact result to stdout")
    action.add_argument("--query", type=Q, nargs=3, metavar=("q", "epsilon", "D"))
    args = cli.parse_args()
    data = inputs()
    if args.check:
        baseline(data)
    model = Model(extract(data))
    if args.query:
        print(json.dumps(model.query(*args.query), default=str, indent=2))
        return
    result = build(model)
    raw = render(result)
    if args.emit:
        sys.stdout.buffer.write(raw)
        return
    require(raw == (HERE / "result.json").read_bytes(), "result.json differs")
    examples(model, result)
    print("OK", {k: len(v) for k, v in result.items()}, sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
