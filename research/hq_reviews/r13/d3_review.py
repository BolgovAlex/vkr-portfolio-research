"""Reproduce the fixed-path D3 signs. Run python -B d3_review.py HQ > d3_review.csv.

HQ contains research/hq_reviews/r11/monthly_effects.csv. No trading code is used.
The SHA in each output row covers 4094 absolute signs (+,0,-) in order of
increasing exclusion mask, with bit 0 the earliest of 12 intervals.
"""
import csv
import io
import sys
from decimal import Decimal as D, localcontext
from hashlib import sha256
from math import prod
from pathlib import Path

PIN = "4e99c551e8397243c0fcadbb19a062e101a1dd15d38c4a9f2e6ed4c7beb83aac"
PEERS = ("history", "equal", "no_cap", "cap_2_5")
GROUPS = {"0": (1, 0, 0, 0), "1": (0, 1, 0, 0), "2": (0, 0, 1, 0),
          "M04": (1, 4, 4, 0), "2021": (0, 0, 0, 1)}
ALL = (1 << 12) - 1


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(hq):
    data = (hq / "research/hq_reviews/r11/monthly_effects.csv").read_bytes()
    require(sha256(data).hexdigest() == PIN, "source SHA-256")
    rows = list(csv.DictReader(io.StringIO(data.decode("utf8"))))
    require(len(rows) == 48, "source size")
    days, amounts = {}, {}
    for path in ("0", "1", "2", "2021"):
        seq = sorted((r for r in rows if r["path"] == path), key=lambda r: r["start"])
        require(len(seq) == 12, path)
        ds = [r["start"] for r in seq] + [seq[-1]["end"]]
        require(ds == sorted(set(ds)) and ds[1:] == [r["end"] for r in seq], path)
        days[path] = ds
        for arm in ("B",) + PEERS:
            p = [D(r[arm + "_start_usd"]) for r in seq]
            q = [D(r[arm + "_end_usd"]) for r in seq]
            require(p[1:] == q[:-1] and p[0] == 100000, (path, arm))
            micro_usd = [x * 10**6 for x in p + q[-1:]]
            require(all(x == int(x) > 0 for x in micro_usd), (path, arm))
            amounts[path, arm] = list(map(int, micro_usd))
    require(days["0"] == days["1"] == days["2"], "unaligned paths")
    days["M04"] = days["0"]
    return days, amounts


def analyze(dates, money, peer, group):
    weights = GROUPS[group]
    paths = list(zip(("0", "1", "2", "2021"), weights))
    # Boundary ratios in integer arithmetic. A deletion splits the surviving
    # calendar into blocks, each represented by its two endpoints.
    def boundary(arm, i):
        return prod(money[p, arm][i]**w for p, w in paths if w)
    B = [boundary("B", i) for i in range(13)]
    X = [boundary(peer, i) for i in range(13)]

    def remaining(mask):
        kept = ALL ^ mask
        starts = kept & ~(kept << 1)
        ends = (kept << 1) & ~kept
        a = b = 1
        for i in range(13):
            if starts & (1 << i):
                a *= X[i]
                b *= B[i]
            if ends & (1 << i):
                a *= B[i]
                b *= X[i]
        return a, b

    def bp(mask):
        a, b = remaining(mask)
        with localcontext() as ctx:
            ctx.prec = 70
            return f"{(D(a)/D(b)).ln()*10000/sum(weights):.6f}"

    def sign(mask):
        a, b = remaining(mask)
        return "+" if a > b else "-" if a < b else "0"

    full = sign(0)
    require(full != "0", "baseline tie")
    signs = "".join(map(sign, range(1, ALL)))
    flip = "-" if full == "+" else "+"
    row = [peer, group, bp(0), signs.count("+"), signs.count("0"), signs.count("-"),
           signs.count(flip), sha256(signs.encode("ascii")).hexdigest(),
           "".join(signs[(1 << i)-1] for i in range(12))]
    for contiguous in (False, True):
        outcomes = []
        for m, result in enumerate(signs, 1):
            if contiguous and (m + (m & -m)) & m:
                continue
            outcomes.append((tuple(i for i in range(12) if (m >> i) & 1), result))
        require(len(outcomes) == (77 if contiguous else 4094), "mask count")
        cuts = [s for s, result in outcomes if result == flip]
        if contiguous:
            row.extend([len(cuts), sum(r == "0" for _, r in outcomes)])
        if not cuts:
            row.extend(["", 0, "", ""])
            continue
        k = min(map(len, cuts))
        witnesses = sorted(s for s in cuts if len(s) == k)
        descriptions = [dates[s[0]] + "/" + dates[s[-1]+1] if contiguous
                        else "+".join(dates[i] for i in s) for s in witnesses]
        row.extend([k, len(witnesses), "|".join(descriptions), bp(sum(1 << i for i in witnesses[0]))])
    return row


def main(hq):
    days, money = read(hq)
    report = io.StringIO()
    table = csv.writer(report, lineterminator="\n")
    table.writerow(["peer", "group", "total_bp", "pos", "zero", "neg", "flips",
                    "signs_sha256", "single_omission_signs", "any_min_k", "any_count_at_min",
                    "any_witnesses", "any_first_bp", "block_flips", "block_ties", "block_min_k",
                    "block_count_at_min", "block_witnesses", "block_first_bp"])
    for peer in PEERS:
        for group in GROUPS:
            table.writerow(analyze(days[group], money, peer, group))
    sys.stdout.buffer.write(report.getvalue().encode("ascii"))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
