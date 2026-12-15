"""Confirm how many monthly contributions support a sign. No trades or refits."""
import csv
import io
import sys
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import combinations
from math import prod
from pathlib import Path


def check(ok, label):
    if not ok:
        raise ValueError(label)


def ratio(r, peer):
    return ((Q(r["B_end_usd"]) / Q(r["B_start_usd"])) /
            (Q(r[peer+"_end_usd"]) / Q(r[peer+"_start_usd"])))


def bp(x, power):
    with localcontext() as ctx:
        ctx.prec = 70
        return (D(x.numerator).ln() - D(x.denominator).ln()) * 10000 / power


def first_reversal(values):
    total = prod(values)
    check(total != 1 and len(values) == 12, "initial sign")
    for n in range(1, 12):
        flip, equality = [], []
        for cut in combinations(range(12), n):
            retained = total / prod(values[t] for t in cut)
            if retained == 1:
                equality.append(cut)
            elif (total > 1) != (retained > 1):
                flip.append((cut, retained))
        if flip:
            return n, flip, equality
    raise ValueError("no strict reversal in nonempty subsets")


def audit(path):
    raw = path.read_bytes()
    check(sha256(raw).hexdigest() == "4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac", path)
    src = list(csv.DictReader(io.StringIO(raw.decode())))
    paths = {i: sorted((r for r in src if r["path"] == i), key=lambda r: r["start"])
             for i in ("0", "1", "2", "2021")}
    check(len(src) == 48 and all(len(x) == 12 for x in paths.values()), "shape")
    labels = lambda i: [(r["start"], r["end"]) for r in paths[i]]
    check(labels("0") == labels("1") == labels("2"), "synchronized M04 calendar")
    for x in paths.values():
        for a, b in zip(x, x[1:]):
            check(a["end"] == b["start"] and all(Q(a[p+"_end_usd"]) == Q(b[p+"_start_usd"])
                  for p in ("B","history","equal","no_cap","cap_2_5")), a["end"])
    print("peer,group,total_bp,min11_bp,max11_bp,first_strict_flip,count,ties_at_k,example_starts,example_bp")
    for peer in ("history", "equal", "no_cap", "cap_2_5"):
        val = {i: [ratio(r, peer) for r in x] for i, x in paths.items()}
        # Raising the weighted geometric mean to the ninth power preserves signs.
        val["M04"] = [a*b**4*c**4 for a, b, c in zip(val["0"], val["1"], val["2"])]
        for label in ("0", "1", "2", "M04", "2021"):
            values = val[label]
            total = prod(values)
            rest = [total/v for v in values]
            power = 9 if label == "M04" else 1
            if peer == "history":
                check(max(rest) < 1 if label == "2021" else min(rest) > 1, label)
            level = [f"{bp(z, power):.6f}" for z in (total, min(rest), max(rest))]
            n, flip, ties = first_reversal(values)
            dates = labels("0" if label == "M04" else label)
            witness, change = flip[0]
            print(peer, label, *level, n, len(flip), len(ties),
                  "|".join(dates[t][0] for t in witness), f"{bp(change, power):.6f}", sep=",")


if __name__ == "__main__":
    audit(Path(sys.argv[1]) / "research/hq_reviews/r11/monthly_effects.csv")
