"""Two-pass monetary decisions and a separate pass for the ready-score radii.

Trust boundary: expected is a frozen digest from an independent complete
enumeration or a pinned complete producer. Never derive it from a suspect file.
Only our own process writes and reads the anonymous internal score spool.
"""
from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from hashlib import sha256
import json
from math import isfinite, lcm
from pickle import dump, load
from tempfile import TemporaryFile

from generate import digest
from pinned import MANIFEST
from radius import radius_from_stats

DECIMAL = Q(1, 10**9)
BINARY = Q.from_float(1e-9)
KINDS = ("J2", "dyadic", "decimal")
STAGES = ("cash_rejected", "reference_unfunded", "matched_control",
          "variance_rejected", "variance_pass")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def fixed_input(spec, expected):
    src = spec["source"]
    require(src["complete"] is True, "unknown coverage")
    require(expected and digest(spec) == expected, "untrusted contract")
    require(spec["inputs"] == MANIFEST and spec["threshold"] == (1e-9).hex(),
            "version or threshold")
    require(src["canonical_version"] == "j2-candidates-v1", "format")
    require(src["status"] in ("selected", "no_robust_candidate", "empty_feasible_set",
                              "zero_budget"), "source unavailable")
    n = len(spec["names"])
    require(n == len(spec["S"]) == len(spec["orders"]), "lengths")
    require(spec["names"] == sorted(set(spec["names"])), "names")
    require(src["canonical_rows"] == src["enumerated_vectors"], "enumeration")
    models = {}
    for role, columns in sorted(spec["models"].items()):
        v = tuple(map(float.fromhex, columns[1]))
        require(len(v) == n and all(map(isfinite, v)), "net")
        models[role] = v
    require(models, "roles")
    return models


def candidates(stream, spec):
    """Check all bytes, including controls and rejections, before certification."""
    stream.seek(0)
    src = spec["source"]
    n = len(spec["names"])
    counts = Counter()
    h = sha256()
    line = stream.readline()
    h.update(line)
    length = len(line)
    require(json.loads(line) == [src["canonical_version"], spec["names"]], "header")
    for line in stream:
        h.update(line)
        length += len(line)
        total, amount, q, funded, m, stage = json.loads(line)
        require(stage in STAGES, "stage")
        counts[stage] += 1
        if stage == "variance_pass":
            require(funded is True and type(total) is int and total > 0
                    and len(q) == n == len(m) and q != m
                    and all(type(x) is int and x >= 0 for x in q+m), "eligible row")
            reserve = Decimal(amount)
            require(reserve.is_finite() and reserve >= 0, "reserve")
            yield (-total, reserve, tuple(q)), tuple(x-y for x, y in zip(q, m))
    require(length == src["canonical_bytes"] and h.hexdigest() == src["canonical_sha256"],
            "journal digest")
    fields = ("cash_rejected", "reference_unfunded", "matched_controls",
              "variance_rejected", "variance_eligible")
    require(sum(counts.values()) == src["canonical_rows"] and
            all(counts[s] == src[f] for s, f in zip(STAGES, fields)), "coverage")


def all_masks(values, peak):
    """-1 means no cancellation. Names follow the pinned order."""
    return ((-1,) if peak == 0 else ()) + tuple(i for i, v in enumerate(values) if v == peak)


def score(delta, net, scaled, worst_mask):
    products = tuple(x*y for x, y in zip(delta, net, strict=True))
    require(all(map(isfinite, products)), "nonfinite product")
    d, index = worst_mask(products)  # pinned fsum then subtract the positive maximum
    require(isfinite(d), "nonfinite score")
    machine = all_masks(products, 0 if index is None else products[index])
    require(machine[0] == (-1 if index is None else index), "machine tie order")
    exact = tuple(x*y for x, y in zip(delta, scaled, strict=True))
    peak = max(0, max(exact, default=0))
    u = sum(exact) - peak
    ideal = all_masks(exact, peak)
    return d, u, machine, ideal


def replay_spool(spool, n):
    spool.seek(0)
    for _ in range(n):
        yield load(spool)
    require(not spool.read(1), "internal row count")


def audit(spec, stream, expected, worst_mask):
    """Return UNKNOWN on a failed prerequisite, never a partial verdict."""
    try:
        nets = fixed_input(spec, expected)
        with TemporaryFile() as spool:
            return compute(spec, stream, nets, worst_mask, spool)
    except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, EOFError,
            OSError, MemoryError) as exc:
        return {"status": "UNKNOWN", "reason": str(exc) or type(exc).__name__}


def compute(spec, stream, nets, worst_mask, spool):
    unit = lcm(DECIMAL.denominator, BINARY.denominator,
               *(v.as_integer_ratio()[1] for vec in nets.values() for v in vec))
    eps = (1e-9, int(BINARY*unit), int(DECIMAL*unit))
    scaled = {r: tuple(int(Q(v)*unit) for v in net) for r, net in nets.items()}
    counters = {r: dict(positive=[0, 0, 0], mask_priority=0, mask_set=0, ties=[0, 0],
                        strict_changes=[0, 0], score_changes=0) for r in nets}
    maxima = {r: [None, None, None] for r in nets}
    n = bits = 0
    for rank, delta in candidates(stream, spec):
        n += 1
        row = []
        for r, net in nets.items():
            f, u, first, second = score(delta, net, scaled[r], worst_mask)
            bits = max(bits, u.bit_length())
            stats = counters[r]
            stats["mask_priority"] += first[0] != second[0]
            stats["mask_set"] += first != second
            stats["ties"][0] += len(first) > 1
            stats["ties"][1] += len(second) > 1
            a, b = f.as_integer_ratio()
            stats["score_changes"] += a*unit != b*u
            stats["strict_changes"][0] += (f > eps[0]) != (u > eps[1])
            stats["strict_changes"][1] += (u > eps[1]) != (u > eps[2])
            for i, d in enumerate((f, u, u)):
                stats["positive"][i] += d > eps[i]
                if maxima[r][i] is None or d > maxima[r][i]:
                    maxima[r][i] = d
            row.append((f, u))
        dump((rank, row, delta), spool, 5)
    size = spool.tell()
    picks = {r: [None, None, None] for r in nets}
    for rank, row, delta in replay_spool(spool, n):
        for r, (f, u) in zip(nets, row, strict=True):
            for i, d in enumerate((f, u, u)):
                if d > eps[i] and maxima[r][i] - d <= eps[i]:
                    old = picks[r][i]
                    if old is None or rank < old[0]:
                        picks[r][i] = (rank, d, delta)

    # A and B require the winning key. This pass never revisits the source.
    rivals = {r: [[None, None] for _ in KINDS] for r in nets}
    for rank, row, delta in replay_spool(spool, n):
        for r, (f, u) in zip(nets, row, strict=True):
            for i, d in enumerate((f, u, u)):
                win = picks[r][i]
                if win is not None and rank != win[0]:
                    ab = rivals[r][i]
                    if rank < win[0] and (ab[0] is None or d > ab[0]):
                        ab[0] = d
                    if ab[1] is None or d > ab[1]:
                        ab[1] = d
    report = {"status": "VERIFIED", "rows": n, "unit": unit, "bits": bits,
              "scale_bits": unit.bit_length(), "spool_bytes": size, "roles": {}}
    for r in nets:
        outcomes = []
        for i, label in enumerate(KINDS):
            choice = picks[r][i]
            factor = 1 if i == 0 else unit
            D = None if choice is None else choice[1]
            A, B = rivals[r][i]
            values = [None if x is None else Q(x)/factor
                      for x in (D, maxima[r][i], B, A, eps[i])]
            limit, attained = radius_from_stats(*values)
            lots = spec["S"] if choice is None else list(choice[0][2])
            ties = []
            if choice is not None:
                f, u, fm, xm = score(choice[2], nets[r], scaled[r], worst_mask)
                require(D == (f if i == 0 else u), "chosen score")
                ties = ["-" if j == -1 else spec["names"][j]
                        for j in (fm if i == 0 else xm)]
            outcomes.append({"lots": lots, "fallback": choice is None,
                             "ties_in_priority_order": ties,
                             "D_G_B_A_e": [None if x is None else str(x) for x in values],
                             "radius": None if limit is None else str(limit),
                             "attained": attained})
        decisions = [(v["lots"], v["fallback"]) for v in outcomes]
        require([*decisions[0], counters[r]["positive"][0]] == spec["machine"][r],
                "source decision or positive count")
        report["roles"][r] = {**counters[r], **dict(zip(KINDS, outcomes)),
                              "decision": "AGREE" if decisions[0] == decisions[1] == decisions[2] else "DIFFER",
                              "same": [decisions[0] == decisions[1],
                                       decisions[1] == decisions[2],
                                       decisions[0] == decisions[2]]}
    return report
