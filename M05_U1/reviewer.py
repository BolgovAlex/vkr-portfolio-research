"""Independent atom-by-atom audit of M05-U1. Run python -B M05_U1/reviewer.py."""

import gzip
import json
import subprocess
import sys
from bisect import bisect_left, bisect_right
from fractions import Fraction as F
from hashlib import sha1, sha256
from itertools import combinations, pairwise, product
from math import lcm
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "1e1bcee190d644e273cdf79cacd0f1af94181e25d3f13c811ae9070ab7be0a9f"
PROTOCOL = "55468bfde92af593536609d1d2730fee2adfb5d2145d8613cb33d04180fb355c"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
CAPS = "research/algorithm_growth/annual_joint_caps/"
EXTERNAL = {"probe_m05.py": "hq", "HQ_REVIEW_R9.md": "r9"}
DATES = {"2017-03-31": "2018-04-03", "2018-04-30": "2019-05-01",
         "2020-12-31": "2021-12-31"}
MASKS = {"series": ("pair_12", "pair_34"), "separated": ("pair_13", "pair_24")}
METHODS = ("kelly", "markowitz")
HALF, EDGE = F(1, 2), F(9, 50)
LIMIT = 10_000


def verified():
    manifest = (HERE / "inputs.json").read_bytes()
    assert sha256(manifest).hexdigest() == MANIFEST
    assert sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest() == PROTOCOL
    blobs = {}
    for entry in json.loads(manifest):
        rev, path = entry["revision"], entry["path"]
        if rev == BASE:
            raw = (ROOT / path).read_bytes()
        else:
            name = Path(path).name
            copy = ROOT.parent / EXTERNAL[name] / name
            raw = copy.read_bytes() if copy.is_file() else subprocess.check_output(
                ["git", "show", f"{rev}:{path}"], cwd=ROOT)
        assert sha256(raw).hexdigest() == entry["sha256"], path
        assert sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == entry["blob"], path
        blobs[path] = raw
    assert len(blobs) == 12
    return blobs


def load_rows(blobs):
    windows = json.loads(gzip.decompress(blobs[CAPS + "transfer/paths.json.gz"]))
    windows["2020-12-31"] = json.loads(gzip.decompress(blobs[CAPS + "paths.json.gz"]))
    assert windows.keys() == DATES.keys()
    rows = {}
    for day, records in windows.items():
        assert sorted(r["mode"] for r in records) == [0, 1, 2]
        for record in records:
            i = record["mode"]
            assert F(record["market"]["weight"]) == F((1, 4, 4)[i], 9)
            for method in METHODS:
                pool = record["results"][f"conservative/{method}/20"]
                assert set(pool) == {"base", *MASKS["series"], *MASKS["separated"]}
                for mask, item in pool.items():
                    key = f"{method}/{day}/{i}/{mask}"
                    assert item["complete"] is True and item["stop"] is None, key
                    assert item["marks"] == 253 and item["last_mark"] == DATES[day], key
                    loss, equity = F(item["loss_usd"]), F(item["retained_equity_usd"])
                    assert loss + F(item["nav_usd"]) == 100_000 and equity >= 0, key
                    rows[key] = loss + equity / 5, equity * 4 / 5
    assert len(rows) == 90
    return rows


# Atom (id, x, y) has mass ((1-q)*x + q*y)/18. Use this same denominator
# for all nine atoms, including the zero-probability ones at q=0 and q=1.
def make_laws():
    labels = list(product(MASKS, DATES, METHODS))
    laws = []
    for family, day, method in labels:
        atoms = []
        for i, weight in enumerate((1, 4, 4)):
            name = f"{method}/{day}/{i}/"
            atoms.append((name + "base", 2 * weight, 0))
            for mask in MASKS[family]:
                atoms.append((name + mask, 0, weight))
        laws.append(atoms)
    groups = {}
    for fam, cal, met in product((*MASKS, "both"), (*DATES, "all"), (*METHODS, "joint")):
        groups[f"{fam}/{cal}/{met}"] = [
            i for i, (f, c, m) in enumerate(labels)
            if fam in (f, "both") and cal in (c, "all") and met in (m, "joint")]
    return laws, groups


def q_nodes(atoms):
    # Every cumulative probability is the mass of some subset. Enumerate
    # even impossible subsets, independently of the order of the losses.
    nodes = {F(0), F(1), HALF}
    for size in range(10):
        for subset in combinations(atoms, size):
            x = sum(a for _, a, _ in subset)
            y = sum(b for _, _, b in subset)
            if y != x:
                q = (F(99 * 18, 100) - x) / (y - x)
                if 0 < q < 1:
                    nodes.add(q)
    assert EDGE in nodes
    return nodes


def delta_nodes(rows):
    # Include every possible quantile switch and zero of the USD margin.
    nodes = {F(-1), F(0), F(1, 100), F(1)}
    for (a, b), (u, v) in combinations([*rows.values(), (F(LIMIT), F(0))], 2):
        if b != v and -1 < (d := (u - a) / (b - v)) < 1:
            nodes.add(d)
    return nodes


def samples(nodes):
    # Inside each open rectangle, the ordering and all CDF decisions are fixed.
    # Quantiles and maxima are affine in delta there. Check nodes and interiors.
    return sorted(nodes | {(a + b) / 2 for a, b in pairwise(sorted(nodes))})


def parse_report(report, rows, laws, groups, qset):
    assert {k: tuple(map(F, v)) for k, v in report["rows"].items()} == rows
    curves = []
    for i, chain in enumerate(report["curves"]):
        left, prev = F(-1), None
        parts = []
        for end, name in chain:
            right = F(end)
            assert left < right <= 1, (i, end)
            a, b = rows[name]
            if prev is not None:
                u, v = rows[prev]
                assert u + v * left == a + b * left, ("discontinuous", i, left)
            parts.append((right, name))
            left, prev = right, name
        assert left == 1
        curves.append(parts)
    assert len(report["thresholds"]) == len(curves)
    used = set()

    def indices(mapping):
        assert mapping.keys() == groups.keys()
        ids = tuple(mapping[k] for k in groups)
        assert all(type(i) is int and 0 <= i < len(curves) for i in ids)
        used.update(ids)
        return ids

    cells = []
    for a, b, brackets, mapping in report["cells"]:
        lo, hi = F(a), F(b)
        assert 0 <= lo <= hi <= 1 and brackets in ("[]", "[)", "(]", "()")
        assert lo < hi or brackets == "[]"
        qset.update((lo, hi))
        cells.append((lo, hi, brackets, indices(mapping)))

    def lookup(q):
        hits = [ids for lo, hi, brackets, ids in cells
                if (q > lo or q == lo and brackets[0] == "[")
                and (q < hi or q == hi and brackets[1] == "]")]
        assert len(hits) == 1, ("q coverage", q, len(hits))
        return hits[0]

    claims = {q: lookup(q) for q in samples(qset)}
    robust = indices(report["robust"])
    assert used == set(range(len(curves)))
    for q, ids in [*claims.items(), (HALF, robust)]:
        for key, idx in zip(groups, ids):
            possible = {name for k in groups[key] for name, a, b in laws[k]
                        if (a and q < 1) or (b and q > 0)}
            for _, row in curves[idx]:
                assert row in possible, ("inactive", key, q, row)
    check_witnesses(report, rows, laws, groups, lookup)
    return curves, claims, robust


def check_witnesses(report, rows, laws, groups, lookup):
    def verify(w):
        law, = groups[w["law"]]
        d, q, v, shift = (F(w[k]) for k in ("delta", "q", "v_before_D", "D"))
        assert 0 <= q <= 1 and -1 <= d <= 1 and shift >= 0
        mass = {}
        names = []
        for name, x, y in laws[law]:
            p = (x * (1 - q) + y * q) / 18
            a, b = rows[name]
            loss = a + b * d
            mass[loss] = mass.get(loss, 0) + p
            if p and loss == v:
                names.append(name)
        assert sum(mass.values()) == 1 and sorted(names) == sorted(w["at_v"]), w
        gt = sum(p for x, p in mass.items() if x > v)
        ge = gt + mass[v]
        fail = sum(p for x, p in mass.items() if x + shift > LIMIT)
        assert gt <= F(1, 100) < ge, w
        assert (gt, ge, fail) == tuple(F(w[k]) for k in ("p_gt_v", "p_ge_v", "p_fail")), w
        return law, d, q, v, shift, fail

    controls = set(product(("separated/2018-04-30/" + m for m in METHODS),
                           (F(0), F(1, 100)), (EDGE, EDGE + F(1, 10**6), HALF)))
    for w in report["controls"]:
        _, d, q, _, shift, _ = verify(w)
        assert shift == 0
        controls.remove((w["law"], d, q))
    assert not controls
    assert len(report["certificates"]) == len(report["curves"])
    for i, cert in enumerate(report["certificates"]):
        law, d, q, v, shift, fail = verify(cert["violation"])
        key = cert["group"]
        assert law in groups[key] and lookup(q)[list(groups).index(key)] == i, cert
        assert d == F(report["thresholds"][i] or 0)
        name = next(name for end, name in report["curves"][i] if d <= F(end))
        a, b = rows[name]
        assert v == a + b * d, cert
        assert F(cert["slack"]) == LIMIT - v
        assert shift == max(0, LIMIT - v) + F(1, 100) and fail > F(1, 100), cert


def claimed_jumps(report, qset, dset):
    intervals = {}
    for jump in report["jumps"]:
        q, side = F(jump["q"]), jump["at"]
        assert 0 < q < 1 and side in ("left", "right") and jump["where"]
        qset.add(q)
        for key, spans in jump["where"].items():
            idx = q, side, key
            assert spans and idx not in intervals
            intervals[idx] = []
            for a, b, brackets in spans:
                lo, hi = F(a), F(b)
                assert -1 <= lo < hi <= 1 and brackets in ("[]", "[)", "(]", "()")
                dset.update((lo, hi))
                intervals[idx].append((lo, hi, brackets))
    # Map each interval to the exact indices of all the nodes and midpoints it covers.
    grid = samples(dset)
    claims = {}
    for idx, spans in intervals.items():
        claims[idx] = []
        for lo, hi, brackets in spans:
            start = (bisect_left if brackets[0] == "[" else bisect_right)(grid, lo)
            stop = (bisect_right if brackets[1] == "]" else bisect_left)(grid, hi)
            claims[idx].extend(range(start, stop))
    return claims


def support(atoms, losses):
    # The loss support is common across q. Merge ties before computing the CDF.
    points = {}
    for name, a, b in atoms:
        x = losses[name]
        prev_a, prev_b = points.get(x, (0, 0))
        points[x] = (prev_a + a, prev_b + b)
    return sorted((x, a, b) for x, (a, b) in points.items())


def cdf(points, q, cap):
    # Integer masses over 18*den(q), losses over scale*den(delta).
    right = q.numerator
    left = q.denominator - right
    total = 18 * q.denominator
    mass, var = 0, None
    for x, a, b in points:
        weight = a * left + b * right
        mass += weight
        if var is None and 100 * mass >= 99 * total:
            assert weight > 0 and 100 * (mass - weight) < 99 * total
            var = x
    assert mass == total and var is not None
    # Translate *every* atom by the available margin and by one more loss
    # unit. For an empty slice check the original CDF at the limit instead.
    shift = max(0, cap - var)
    passed = failed = 0
    for x, a, b in points:
        weight = a * left + b * right
        if x + shift <= cap:
            passed += weight
        if x + shift + 1 <= cap:
            failed += weight
    assert (100 * passed >= 99 * total) == (var <= cap)
    assert 100 * failed < 99 * total
    return var


def check(report, rows):
    laws, groups = make_laws()
    qset, dset = q_nodes(laws[0]), delta_nodes(rows)
    for chain in report["curves"]:
        dset.update(F(end) for end, _ in chain)
    expected = claimed_jumps(report, qset, dset)
    curves, claims, robust = parse_report(report, rows, laws, groups, qset)
    last_pass = [None] * len(curves)
    scale = lcm(*(x.denominator for pair in rows.values() for x in pair))
    integers = {k: (int(a * scale), int(b * scale)) for k, (a, b) in rows.items()}
    names = list(groups)
    selections = list(groups.values())
    owners = [{name: [k for k in members if any(atom[0] == name for atom in laws[k])]
               for name in rows} for members in selections]
    tested, jumps = 0, {}
    for position, delta in enumerate(samples(dset)):
        unit = scale * delta.denominator
        cap = LIMIT * unit
        losses = {k: a * delta.denominator + b * delta.numerator
                  for k, (a, b) in integers.items()}
        supports = [support(law, losses) for law in laws]
        active = [next(name for end, name in chain if delta <= end) for chain in curves]
        predicted = [losses[name] for name in active]
        candidates = [[source[row] for row in active] for source in owners]
        worst = [None] * len(groups)
        old, prior_q = None, None
        for q, ids in claims.items():
            risks = [cdf(points, q, cap) for points in supports]
            tested += len(risks)
            if delta in (0, F(1, 100)):
                for method in METHODS:
                    key = "separated/2018-04-30/" + method
                    row = f"{method}/2018-04-30/0/pair_24"
                    law, = groups[key]
                    assert max(x for x, _, _ in supports[law]) == losses[row]
                    if q <= EDGE:
                        assert q / 18 <= F(1, 100) and risks[law] < losses[row]
                    else:
                        assert q / 18 > F(1, 100) and risks[law] == losses[row]
            actual = []
            for j, members in enumerate(selections):
                value = max(risks[k] for k in members)
                actual.append(value)
                idx = ids[j]
                assert predicted[idx] == value, (
                    names[j], q, delta, active[idx], F(predicted[idx], unit), F(value, unit))
                assert any(risks[k] == value for k in candidates[j][idx]), (
                    "witness law", names[j], q, delta, active[idx])
                if worst[j] is None or value > worst[j]:
                    worst[j] = value
            # Adjacent samples alternate between a q-node and an open interval.
            if old is not None and old != actual:
                point, side = (q, "right") if q in qset else (prior_q, "left")
                for j, value in enumerate(actual):
                    if old[j] != value:
                        jumps.setdefault((point, side, names[j]), []).append(position)
            old, prior_q = actual, q
        for j, members in enumerate(selections):
            full = max(x for k in members for x, _, _ in supports[k])
            assert worst[j] == full == predicted[claims[HALF][j]] == predicted[robust[j]], (
                "all q", names[j], delta)
        if delta >= 0:
            for i, value in enumerate(predicted):
                if value <= cap:
                    last_pass[i] = delta
    assert expected.keys() == jumps.keys(), expected.keys() ^ jumps.keys()
    for key in jumps:
        assert jumps[key] == expected[key], ("jump intervals", key)
    for i, end in enumerate(report["thresholds"]):
        assert last_pass[i] == (None if end is None else F(end)), ("D=0", i, last_pass[i], end)
    print(f"q={len(claims)}, delta={2 * len(dset) - 1}, CDF={tested}, groups={len(groups)}, "
          f"curves={len(curves)}, segments={sum(map(len, curves))}")
    for method in (*METHODS, "joint"):
        i = robust[names.index("both/all/" + method)]
        print(method, "D=0 max epsilon", last_pass[i], "curve", i)
    print(f"jumps={len(report['jumps'])}, jump groups={len(jumps)}, "
          f"certificates={len(report['certificates'])}, controls={len(report['controls'])}")
    print("PASS: exact CDFs, ties, limits, q=9/50, all q and delta cells")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    print("Python", sys.version.split()[0])
    blobs = verified()
    rows = load_rows(blobs)
    candidate = (HERE / "result.json").read_bytes()
    print("Inputs verified. result.json SHA256", sha256(candidate).hexdigest())
    check(json.loads(candidate), rows)
