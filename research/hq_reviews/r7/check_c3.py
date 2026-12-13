"""Independent nominal check of the C3 journal after the archived J2 replay.

No strategy imports, market reader, discovery of paths, scoring or resume.
The handoff comes from a separately verified reviewer. No output of lot IDs.
"""
import argparse
import hashlib
import itertools
import json
import random
from fractions import Fraction
from pathlib import Path

RUN = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
NATIVE = "ae6cf656d90b2990c8a684206b9348a5613bb39e574a0a32b2f49429c0f57014"
FIRST = "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44"
COMMON = "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631"
FILES = {"first-decision.json", "common-book.json", "second-decision.json",
         "second-admission.json", "second-inputs.json", "second-window.npy"}
DAYS = ["2021-06-30", "2021-07-30"]
VERSION = "j2-candidates-v1"


def check(ok, label):
    if not ok:
        raise ValueError(label)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read(path, expected):
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == expected, "hash " + path.name)
    return json.loads(data)


def integer(text):
    x = Fraction(text)
    check(x > 0 and x.denominator == 1, "positive integer")
    return int(x)


def inputs(native, decision):
    names = tuple(sorted(native))
    marks = [integer(Fraction(decision["signal"]["prices"][k]) * 100) for k in names]
    ref = {k: integer(q) for k, q, _ in decision["reference"]["orders"] if Fraction(q) > 0}
    check(len(ref) == 22 and ref.keys() <= native.keys(), "reference support")
    s = [ref.get(k, 0) for k in names]
    n = [integer(native[k]) for k in names]
    ceiling = max(p*q for p, q in zip(marks, s))
    caps = [min(q, ceiling//p) for p, q in zip(marks, n)]
    check(all(q <= c for q, c in zip(s, caps)), "cap")
    order = sorted(range(len(n)), key=lambda i: (n[i]*marks[i], names[i]))
    small = set(order[:len(n)//2])
    return names, marks, caps, s, small


def group(items, target, center, allowance):
    # Enumerate both halves by Cartesian products. Join only on final sums.
    lo, hi = max(0, center-allowance), min(target, center+allowance)
    prices = [p for p, _ in items]
    def half(block):
        limits = [range(min(c, hi//p)+1) for p, c in block]
        return [(sum(x*p for x, (p, _) in zip(q, block)), q)
                for q in itertools.product(*limits)]
    mid = len(items)//2
    left, right = half(items[:mid]), half(items[mid:])
    leaves = sorted((x+y, a+b) for x, a in left for y, b in right if lo <= x+y <= hi)
    leaves.sort(key=lambda t: t[1])
    # Each productive prefix is reached exactly once. Count all attempted
    # children of that prefix, including those reaching no leaf.
    trials = 0
    for j, (price, cap) in enumerate(items):
        prefixes = {lots[:j] for _, lots in leaves}
        for prefix in prefixes:
            spent = sum(q*p for q, p in zip(prefix, prices))
            trials += 1 + min(cap, (hi-spent)//price)
    shifts = sum(1+min(c, target//p) for p, c in items)
    return leaves, shifts, trials


def plan(marks, caps, s, small):
    target = sum(p*q for p, q in zip(marks, s))
    a = 2*target//100
    idx = [[i for i in range(len(s)) if (i in small) == b] for b in (True, False)]
    budgets = [sum(marks[i]*s[i] for i in ix) for ix in idx]
    groups = [group([(marks[i], caps[i]) for i in ix], target, b, a)
              for ix, b in zip(idx, budgets)]
    leaves, shifts, trials = zip(*groups)
    sizes = list(map(len, leaves))
    pairs = sizes[0]*sizes[1]
    counters = dict(target_cents=target, allowance_cents=a, group_budget_cents=budgets,
                    group_roots=[1, 1], group_leaves=sizes, group_trials=list(trials),
                    group_shifts=list(shifts), pair_trials=pairs, support_shifts=sum(shifts),
                    work=2+sum(shifts)+sum(trials)+pairs)
    order = idx[0]+idx[1]
    positions = [order.index(i) for i in range(len(s))]
    def generate():
        for x, u in leaves[0]:
            for y, v in leaves[1]:
                if target-a <= x+y <= target:
                    z = u+v
                    yield x+y, [z[i] for i in positions]
    return counters, generate()


def scan(stream, names, expected):
    check(json.loads(stream.readline()) == [VERSION, list(names)], "header")
    parts = [0, 0, 0]
    for index, (total, lots) in enumerate(expected, 1):
        row = json.loads(stream.readline())
        check(isinstance(row, list) and len(row) == 6 and type(row[0]) is int
              and row[0] == total and type(row[2]) is list
              and all(type(q) is int for q in row[2]) and row[2] == lots,
              f"nominal or lots at row {index}")
        parts[0 if total < 73668 else 1 if total == 73668 else 2] += 1
    check(stream.read(1) == b"", "excess row")
    return parts


def audit(frozen, proof, native_path, proof_sha):
    b = read(proof, proof_sha)
    check(b["kind"] == "p37-j2-independent-recalculation-v2" and b["status"] == "passed", "proof")
    binding = b["binding"]
    check(binding["code"]["commit"] == RUN and binding["source"] == "p19-mode1-base"
          and binding["schema"] == "p37-j2-handoff-v2", "revision or source")
    hashes = binding["files_sha256"]
    check(set(hashes) == FILES and hashes["first-decision.json"] == FIRST
          and hashes["common-book.json"] == COMMON, "A3 prefix or file set")
    journal = frozen/"candidates.jsonl"
    def verify():
        check(digest(proof) == proof_sha and digest(native_path) == NATIVE, "external hashes")
        for f, h in hashes.items():
            check(digest(frozen/f) == h, f)
        for f, field in (("attempt.json", "attempt_sha256"), ("result.json", "result_sha256"),
                         ("candidates.jsonl", "candidate_sha256")):
            check(digest(frozen/f) == binding[field], f)
    verify()
    result = read(frozen/"result.json", binding["result_sha256"])
    check(result["status"] == "awaiting_independent_review"
          and result["requested_tape"] == result["received_tape"] == DAYS
          and result["handoff"] == {k:v for k,v in binding.items() if k != "result_sha256"}, "boundary")
    decision = read(frozen/"second-decision.json", hashes["second-decision.json"])
    check(decision["signal"]["day"] == DAYS[1], "signal")
    raw = read(native_path, NATIVE)
    native = dict(raw)
    check(len(raw) == len(native) == 27, "native support")
    names, *geometry = inputs(native, decision)
    counters, expected = plan(*geometry)
    check(counters["group_budget_cents"] == [29062, 46073] and counters["target_cents"] == 75135
          and counters["group_leaves"] == [985, 1768] and counters["support_shifts"] == 61
          and counters["work"] <= 1849391, "C1 or J2")
    with journal.open("rb") as stream:
        parts = scan(stream, names, expected)
    check(parts == [18182, 546, 769624], "C1 partition")
    counters.update(enumerated_vectors=sum(parts), nominal_rejected=counters["pair_trials"]-sum(parts),
                    canonical_rows=sum(parts), canonical_bytes=journal.stat().st_size,
                    canonical_version=VERSION, canonical_sha256=binding["candidate_sha256"],
                    complete=True, counter_version="j2-work-v1")
    selection = decision["selection"]
    for k, v in counters.items():
        check(json.dumps(selection[k]) == json.dumps(v), k)
    check(binding["canonical_rows"] == sum(parts), "row count")
    verify()
    return dict(nominal_only=True, split=parts, **counters)


def self_test():
    from io import BytesIO
    rng = random.Random(370713)
    count = 0
    for _ in range(300):
        n = rng.randrange(2, 8)
        prices = [rng.randrange(1, 70) for i in range(n)]
        caps = [rng.randrange(3) for i in range(n)]
        caps[0] = 2
        s = [rng.randrange(c+1) for c in caps]
        s[0] = 1
        small = {i for i in range(n) if rng.randrange(2)}
        counters, it = plan(prices, caps, s, small)
        got = list(it)
        target = sum(x*y for x,y in zip(prices, s))
        want = []
        for q in itertools.product(*(range(c+1) for c in caps)):
            total = sum(x*y for x,y in zip(prices, q))
            if 0 <= target-total <= target//50 and all(
                    abs(sum((q[j]-s[j])*prices[j] for j in range(n) if (j in small)==b)) <= target//50
                    for b in (True, False)):
                want.append((total, list(q)))
        key = lambda t: [t[1][i] for i in sorted(range(n), key=lambda i:i not in small)]
        check(got == sorted(want, key=key), "direct enumeration")
        count += len(got)
    def line(obj):
        return json.dumps(obj).encode()+b"\n"
    header = line([VERSION, ["a", "b"]])
    example = [(73668,[1,0]),(73668,[0,1])]
    p, q = [line([u, "1", z, True, None, "test"]) for u,z in example]
    check(scan(BytesIO(header+p+q), ("a","b"), example) == [0,2,0], "positive")
    for data in (p+p, q+p, p, p+q+q, p+q.replace(b"73668",b"73667")):
        try:
            scan(BytesIO(header+data), ("a","b"), example)
        except ValueError:
            continue
        raise AssertionError("corruption accepted")
    return dict(cases=300, vectors=count, rejected=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    for flag in ("frozen", "native", "receipt"):
        parser.add_argument("--"+flag, type=Path)
    parser.add_argument("--receipt-sha256")
    args = parser.parse_args()
    if args.self_test:
        print(json.dumps(self_test()))
    elif all((args.frozen, args.receipt, args.receipt_sha256, args.native)):
        print(json.dumps(audit(args.frozen, args.receipt, args.native, args.receipt_sha256), sort_keys=True))
    else:
        parser.error("supply the four inputs or --self-test")
