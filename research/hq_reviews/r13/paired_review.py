"""Independent exact check of paired 99% VaR on the archived T2 aggregates.

Usage: python -I -B paired_review.py BASE SOL U4
BASE f434111fe22c259a61ba0f2f3e01042a452af96c
SOL  b128e145b3b15314a91aa1e424b58bc69bde0749
U4   f267714ac40734caf6be62d58956789464dbd89b

No ledger replay. Fixed decisions, fills and terminal marks before the stress.
For the actual T2 amounts we also permit any partial write-off in [0,R].
"""
import csv
import gzip
import io
import json
import sys
from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
from typing import NamedTuple


E = F(1, 100)
D = F("2303.957476")
CAP = Path("research/algorithm_growth/annual_joint_caps")
REC = Path("research/algorithm_growth/m05_t2_r12/evidence")
DATES = ("2017-03-31", "2018-04-30", "2020-12-31")
METHODS = ("kelly", "markowitz")


class Atom(NamedTuple):
    name: str
    digest: str
    a: F
    b: F
    rights: F
    pinned: bool


def ensure(ok, name):
    if not ok:
        raise ValueError(name)


def read(path, digest):
    buf = path.read_bytes()
    ensure(sha256(buf).hexdigest() == digest, f"SHA-256 {path}")
    return buf


def usd(x):
    micro = x * 10**6
    if micro.denominator != 1:
        return str(x)
    a, b = divmod(abs(micro.numerator), 10**6)
    return ("-" if x < 0 else "") + f"{a}.{b:06d}"


def inputs(base, sol, u4):
    cfg = read(base/CAP/"protocol.json", "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7")
    sub = read(base/CAP/"transfer/protocol.json", "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337")
    ab = read(base/CAP/"transfer/paths.json.gz", "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73")
    c = read(base/CAP/"paths.json.gz", "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb")
    csv_buf = read(sol/REC/"t2_status.csv", "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36")
    rec_buf = read(sol/REC/"independent-review.json", "1b048b71c63bbe04c265cfdc7896d29d468efa1d79c59c781cacd2d5f17421a7")
    nine_buf = read(u4/"M05_U4/nine.json", "6e26938b09ff16cb34c6fa7e7c4657840071b56521e9891ef55bc880132b5836")
    t1 = read(sol/"research/algorithm_growth/m05_t1_r10/evidence/independent-review.json",
              "f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775")
    prev = json.loads(t1)["books"]
    conf, alt = json.loads(cfg), json.loads(sub)
    nine = json.loads(nine_buf)["fixed"]
    ensure(len(nine) == 9 and all(F(x) == 0 for x in nine.values()), "U4 hypothetical")
    archive = json.loads(gzip.decompress(ab))
    archive[conf["origin"]] = json.loads(gzip.decompress(c))
    ensure(set(archive) == set(DATES) and F(conf["profiles"]["conservative"]["confidence"]) == 1-E, "dates")
    review = json.loads(rec_buf)["books"]
    rows = list(csv.DictReader(io.StringIO(csv_buf.decode())))
    by_key = {r["key"]: r for r in rows}
    ensure(len(rows) == len(by_key) == len(review) == 90 and review.keys() == by_key.keys(), "keys")
    data, aliases, loss = {}, {}, {}
    for letter, day in zip("ABC", DATES):
        pin = sha256(cfg if letter == "C" else cfg + b"\0" + sub + b"\0" + day.encode()).hexdigest()
        terminal = (conf if letter == "C" else alt["calendars"][day])["terminal"]
        for mode, source in enumerate(archive[day]):
            ensure(source["mode"] == mode and source["protocol_sha256"] == pin, "mode")
            weight = F((1, 4, 4)[mode], 9)
            ensure(F(source["market"]["weight"]) == weight, "weights")
            for method in METHODS:
                records = source["results"][f"conservative/{method}/20"]
                for mask in conf["access"]:
                    key = f"{day}/{mode}/{method}/{mask}"
                    r, t, s = by_key[key], review[key], records[mask]
                    h = s["trace_sha256"]
                    ensure(h == t["trace_sha256"] == r["trace_sha256"] == r["trace_seen_sha256"], key)
                    receipt = prev[f"{method}-{mask}"] if r["batch"] == "T1" else t
                    ensure(h == receipt["trace_sha256"] and receipt["witness_sha256"] == r["witness_sha256"] and F(r["regime_weight"]) == weight, key)
                    ensure(s["complete"] is True and s["last_mark"] == terminal and s["marks"] == t["marks"] == 253, key)
                    ensure(s["fills"] == t["fills"] and s["orders"] == t["orders"], key)
                    known = r["batch"] == "T1"
                    ensure(int(r["engine_calls"]) == int(not known) and (known or r["protocol_sha256"] == pin), key)
                    v, e = F(s["nav_usd"]), F(s["retained_equity_usd"])
                    rights = F(t["rights_accrued_usd"]) - F(t["rights_paid_usd"])
                    ensure(rights == F(t["dividend_receivables_usd"]) == F(r["R_usd"]) >= 0, key)
                    ensure((int(r["open_claims"]) > 0) == (rights > 0) and (not known or rights == 0), key)
                    ensure(e == F(r["equity_usd"]) == F(t["marked_positions_usd"]), key)
                    ensure(v == F(r["nav_usd"]) == F(t["nav_usd"]) == 100000-F(s["loss_usd"]), key)
                    other = sum(F(t[x]) for x in ("settled_cash_usd", "unsettled_sales_usd"))
                    ensure(other == F(r["settled_cash_usd"]) + F(r["unsettled_sales_usd"]) == v - rights - e, key)
                    a, b = 100000-v+e/5, 4*e/5
                    ensure(aliases.setdefault(h, (method,a,b,rights)) == (method,a,b,rights), key)
                    amt = a + b*E + rights
                    ensure(amt == F(t["loss_after_writeoff_usd"]) == F(r["loss_after_writeoff_usd"]) <= 10000, key)
                    loss[key] = amt
                    lab = f"{letter}/{mode}/{mask}"
                    data[letter, method, mode, mask] = Atom(lab, h, a, b, rights, known)
    ensure(len(data) == 90 and len(aliases) == 85 and nine.keys() <= aliases.keys(), "hash scope")
    ensure(sum(x.pinned for x in data.values()) == 3, "T1")
    ensure(all(0 <= z[3] <= D for z in aliases.values()), "T2 outside conditional bound")
    pos = [x for x in data.values() if x.rights > 0]
    print("verified keys / hashes / positive keys / positive hashes / max R / max loss USD",
          len(data), len(aliases), len(pos), len({x.digest for x in pos}),
          usd(max(x.rights for x in pos)), usd(max(loss.values())))
    selected = [x for (_, m, _, _), x in data.items() if m == "markowitz" and x.digest in nine]
    ensure(len(selected) == 9 and {x.digest for x in selected} == nine.keys(), "nine mapping")
    print("U4 nine observed (Markowitz)", " ".join(x.name+"="+usd(x.rights) for x in sorted(selected)))
    return data, conf["families"], set(nine)


def q_cells():
    # Mass at q = (a + b*q) / 18; all points where any subset has mass 1%.
    ab = [(2*n, -2*n) if j == 0 else (0, n) for n in (1,4,4) for j in range(3)]
    cut = {F(0), F(1)}
    for use in product((0,1), repeat=9):
        a,b = (sum(x[j]*i for x,i in zip(ab,use)) for j in (0,1))
        if b and 0 < (q := (18*E-a)/b) < 1:
            cut.add(q)
    cells = []
    last = None
    for q in sorted(cut):
        if last is not None:
            cells.append((last, q, (last+q)/2))
        cells.append((q, q, q))
        last = q
    return [(lo, hi, mid, tuple((a+b*mid)/18 for a,b in ab)) for lo,hi,mid in cells]


def rank_certificate(atoms):
    # Any admissible independent partial amounts z_i in [0,R_i].
    # Each pairwise difference is affine in the three variables delta, z_i, z_j.
    strict, tied = [], 0
    for x,y in combinations(atoms, 2):
        corners = [(x.a-y.a)+(x.b-y.b)*d+i-j
                   for d,i,j in product((-E,E), (0,x.rights), (0,y.rights))]
        if min(corners) == max(corners) == 0:
            tied += 1
        else:
            ensure(min(corners) > 0 or max(corners) < 0, "ordering changes")
            strict.append(min(map(abs,corners)))
    return strict, tied


def quantile(values, mass):
    # Lower quantile: use direct CDF, including ties and zero-mass atoms.
    cumulative = F(0)
    for value, i in sorted((v,i) for i,v in enumerate(values)):
        cumulative += mass[i]
        if cumulative >= 1-E:
            return value
    raise ArithmeticError("missing probability")


def segment(first, last):
    left = "[" if first[0] == first[1] else "("
    right = "]" if last[0] == last[1] else ")"
    return f"{left}{first[0]},{last[1]}{right}"


def merged(cells, values):
    start = 0
    for i in range(1,len(cells)+1):
        if i == len(cells) or values[i] != values[start]:
            yield segment(cells[start],cells[i-1]), values[start]
            start = i


def add(x, d, z):
    return x.a + d*x.b + z


def observed(k, m, cell):
    mass = cell[3]
    ranges = []
    active = []
    for atoms in (k,m):
        point = quantile([x.a for x in atoms], mass)
        subset = [x for x in atoms if x.a == point]
        ensure(len({(x.a,x.b,x.rights) for x in subset}) == 1, "tie ambiguity")
        active.append(subset[0])
    x,y = active
    for paid in (0,1):
        endpoint = []
        for d in (-E,F(0),E):
            args = [[add(t,d,paid*t.rights) for t in atoms] for atoms in (k,m)]
            v,w = (quantile(z,mass) for z in args)
            ensure(v == add(x,d,paid*x.rights) and w == add(y,d,paid*y.rights), "active")
            endpoint.append(v-w)
        ensure(2*endpoint[1] == endpoint[0]+endpoint[2], "linearity")
        ranges.extend((min(endpoint),max(endpoint)))
    return (*ranges,x.rights,y.rights)


def conditional(k,m,cells,nine,mode,limit=D):
    # Minimum over price error at fixed q. For each policy the VaR is affine
    # between changes in order of its atom losses. Test endpoints and crossings.
    def extra(x):
        if x.pinned:
            return F(0)
        if x.digest in nine:
            return x.rights if mode == "observed" else F(0)
        return limit
    lines = ([(x.a,x.b) for x in k],[(x.a+extra(x),x.b) for x in m])
    ds = {-E,E}
    for group in lines:
        for (a,b),(c,d) in combinations(group,2):
            if b != d and -E < (p := (c-a)/(b-d)) < E:
                ds.add(p)
    pairs = [([a+b*d for a,b in lines[0]], [a+b*d for a,b in lines[1]]) for d in sorted(ds)]
    return [min(quantile(v,p)-quantile(w,p) for v,w in pairs) for _,_,_,p in cells]


def main(base, sol, u4):
    data, families, nine = inputs(base, sol, u4)
    cells = q_cells()
    print("q cells including singletons",len(cells))
    strict, ties = [], 0
    all_values = []
    guarantees = {}
    groups = {}
    print("calendar family q before_min before_max after_min after_max active_R_K active_R_M")
    for day, family in product("ABC", families):
        k,m = ([data[day,method,i,mask] for i in range(3) for mask in ["base",*families[family]]]
               for method in METHODS)
        groups[day,family] = k,m
        for group in (k,m):
            distances, count = rank_certificate(group)
            strict.extend(distances)
            ties += count
        points = [observed(k,m,cell) for cell in cells]
        all_values.extend(points)
        for label, point in merged(cells,points):
            print(day,family,label,*map(usd,point))
        for mode in ("zero","observed"):
            guarantees[day,family,mode] = conditional(k,m,cells,nine,mode)
    print("pair orders strict / tied / minimum gap USD",len(strict),ties,usd(min(strict)))
    print("all actual before/after min/max USD",
          usd(min(r[0] for r in all_values)),usd(max(r[1] for r in all_values)),
          usd(min(r[2] for r in all_values)),usd(max(r[3] for r in all_values)))
    for mode in ("zero","observed"):
        worst=min(min(v) for key,v in guarantees.items() if key[-1]==mode)
        for key,vals in guarantees.items():
            if key[-1] == mode:
                for qrange,val in merged(cells,vals):
                    if val == worst:
                        print("conditional nine",mode,"lowest USD",usd(worst),*key[:2],qrange)
    # Does every one of the nine observations matter if unbound coordinates
    # are allowed to reach D? Removing a pin means restoring [0,D].
    necessary = 0
    for h in sorted(nine):
        name = next(x.name for x in data.values() if x.digest == h)
        worst = min(min(conditional(k,m,cells,nine-{h},"observed"))
                    for k,m in groups.values() if any(x.digest==h for x in m))
        necessary += worst <= 0
        print("conditional omit",name,"lowest USD",usd(worst))
    print("individually necessary in this conditional model",necessary)


if __name__ == "__main__":
    main(*map(Path,sys.argv[1:]))
