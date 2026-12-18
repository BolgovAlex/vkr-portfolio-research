"""Independent exact check of the T3 aggregate evidence. No optimizer or engine."""
import argparse
import csv
import gzip
import io
import json
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha1, sha256
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

BASE_AREA = Path("research/algorithm_growth/annual_joint_caps")
SOL_AREA = Path("research/algorithm_growth/m05_t2_r12/evidence")
EPS = Q(1, 100)
D = Q("2303.957476")
CAP = 10000
PINS = {
    "protocol.json": "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7",
    "paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb",
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
    "t2_status.csv": "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36",
    "independent-review.json": "1b048b71c63bbe04c265cfdc7896d29d468efa1d79c59c781cacd2d5f17421a7",
    "inputs.json": "fa0528e64eb262e07bd3e87d66882642425f5762fed1ce53881041d734d36313",
    "nine.json": "6e26938b09ff16cb34c6fa7e7c4657840071b56521e9891ef55bc880132b5836",
    "result.json": "8ab9a98a7a50f1c6d79d35e9cdebc71788ecbd4cf2916529f63a5fd22cb8d08b",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def pinned(root, name):
    buf = (root / name).read_bytes()
    require(sha256(buf).hexdigest() == PINS[name], f"SHA {name}")
    return buf


class Atom(NamedTuple):
    key: str
    digest: str
    intercept: Q
    slope: Q
    rights: Q
    old: bool
    weight: Q

    def price(self, delta, add=0):
        return self.intercept + self.slope * delta + add


def money(base, sol):
    t1_raw = (sol/"research/algorithm_growth/m05_t1_r10/evidence/independent-review.json").read_bytes()
    require(sha256(t1_raw).hexdigest()=="f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775", "T1 pin")
    prior = json.loads(t1_raw)["books"]
    sol, base = sol / SOL_AREA, base / BASE_AREA
    plan = json.loads(pinned(base, "protocol.json"))
    archive = json.loads(gzip.decompress(pinned(base, "transfer/paths.json.gz")))
    archive[plan["origin"]] = json.loads(gzip.decompress(pinned(base, "paths.json.gz")))
    table = list(csv.DictReader(io.StringIO(pinned(sol, "t2_status.csv").decode())))
    audit = json.loads(pinned(sol, "independent-review.json"))["books"]
    idx = {r["key"]: r for r in table}
    require(len(idx) == len(table) == len(audit) == 90 and idx.keys() == audit.keys(), "keys")
    atoms, aliases, capsule = {}, {}, {}
    total_calls = 0
    for origin, scenarios in archive.items():
        for scenario in scenarios:
            regime, weight = scenario["mode"], Q(scenario["market"]["weight"])
            require(weight == (Q(1,9),Q(4,9),Q(4,9))[regime], origin)
            for method in plan["methods"]:
                for mask in plan["access"]:
                    item = scenario["results"][f"conservative/{method}/20"][mask]
                    key = f"{origin}/{regime}/{method}/{mask}"
                    r, t = idx[key], audit[key]
                    require(key == "/".join(r[name] for name in ("calendar_origin","regime","method","mask"))
                            and Q(r["regime_weight"]) == weight, key)
                    digest = r["trace_sha256"]
                    require(digest == item["trace_sha256"] == t["trace_sha256"] == r["trace_seen_sha256"]
                            and r["witness_sha256"] == (prior[f"{method}-{mask}"] if r["batch"]=="T1" else t)["witness_sha256"], key)
                    c,u,e,x = (Q(t[name]) for name in ("settled_cash_usd","unsettled_sales_usd",
                                                        "marked_positions_usd","dividend_receivables_usd"))
                    require((c,u,e,x) == tuple(Q(r[name]) for name in ("settled_cash_usd","unsettled_sales_usd",
                                                                     "equity_usd","R_usd")), key)
                    accr, paid = Q(t["rights_accrued_usd"]), Q(t["rights_paid_usd"])
                    require(x == accr - paid >= 0 and bool(t["open_claims"]) == bool(x)
                            and int(r["open_claims"]) == t["open_claims"]
                            and int(r["paid_claims"]) == t["paid_claims"], key)
                    nav = c + u + e + x
                    require(nav == Q(r["nav_usd"]) == Q(t["nav_usd"]) == Q(item["nav_usd"])
                            and e == Q(item["retained_equity_usd"]), key)
                    l0 = Q(plan["initial_usd"]) - nav + e / 5
                    entry = Atom(key, digest, l0, 4*e/5, x, r["batch"]=="T1", weight)
                    low, high = entry.price(EPS), entry.price(EPS, x)
                    require(high <= CAP and high == Q(r["loss_after_writeoff_usd"]) ==
                            Q(t["loss_after_writeoff_usd"]) and Q(r["slack_before_writeoff_usd"]) == CAP-low, key)
                    require(aliases.setdefault(digest,(method,c,u,e,x)) == (method,c,u,e,x), key)
                    require(r["status"] == t["status"] == "PASS" and
                            int(r["engine_calls"]) == int(not entry.old), key)
                    atoms[key] = entry
                    capsule[key] = (c,u,e,x,accr,paid,low,high)
                    total_calls += int(r["engine_calls"])
    require(len(atoms) == 90 and len(aliases) == 85 and total_calls == 87, "coverage")
    require(Counter(Counter(a.digest for a in atoms.values()).values()) == {1:82,2:1,3:2}, "alias multiplicity")
    return plan, atoms, capsule


def weights(atom):
    mask = atom.key.split("/")[-1]
    return (atom.weight, -atom.weight) if mask == "base" else (Q(0), atom.weight/2)


def winner(atoms, values, q):
    momentum = Q(0)
    for i in sorted(range(len(values)), key=lambda index: (values[index], index), reverse=True):
        a,b = weights(atoms[i])
        momentum += a + b*q
        if momentum > EPS:
            return i
    raise ValueError("tail")


def cuts(atoms, values):
    out = {Q(0),Q(1)}
    a,b = Q(0),Q(0)
    for i in sorted(range(len(values)), key=lambda index: (values[index], index), reverse=True):
        c,d = weights(atoms[i])
        a,b = a+c,b+d
        if b:
            q = (EPS-a)/b
            if 0 < q < 1:
                out.add(q)
    require(a == 1 and b == 0, "probability support")
    return out


def regions(cuts):
    left = None
    for q in sorted(cuts):
        if left is not None:
            yield left,q,(left+q)/2
        yield q,q,q
        left = q


def rank_box(atoms):
    strict, tied = [], 0
    for x,y in combinations(atoms,2):
        shift = abs(x.slope-y.slope)*EPS
        g0,g1 = (-y.rights,x.rights) if x.digest != y.digest else (Q(0),Q(0))
        lo,hi = x.intercept-y.intercept-shift+g0, x.intercept-y.intercept+shift+g1
        if lo == hi == 0:
            tied += 1
        else:
            require(lo > 0 or hi < 0, f"unstable full/partial order {x.key} {y.key}")
            strict.append(min(abs(lo),abs(hi)))
    return strict,tied


def same_law(atoms, masks, origin):
    return tuple(tuple(atoms[f"{origin}/{mode}/{method}/{mask}"]
                       for mode in range(3) for mask in ("base",*masks))
                 for method in ("kelly","markowitz"))


def q_spans(cells, values):
    def interval(first,last):
        return ("[" if first[0] == first[1] else "(") + str(first[0]) + "," + str(last[1]) + (
                "]" if last[0] == last[1] else ")")
    first = 0
    for i in range(1,len(cells)+1):
        if i == len(cells) or values[i] != values[first]:
            yield interval(cells[first], cells[i-1]), values[first]
            first = i


def actual(groups):
    base = [[a.intercept for a in atoms] for atoms in groups]
    cells = list(regions(set().union(*(cuts(group, values) for group,values in zip(groups,base)))))
    rows = []
    for _,_,q in cells:
        x,y = (group[winner(group, values, q)] for group,values in zip(groups,base))
        values = [x.price(d)-y.price(d) for d in (-EPS,EPS)]
        lo,hi = min(values),max(values)
        shift = x.rights-y.rights
        rows.append((lo,hi,lo+shift,hi+shift,lo-y.rights,hi+x.rights,x.rights,y.rights))
    return list(q_spans(cells,rows))


def conditional(groups, fixed):
    left,right = groups
    add = tuple(y.rights if y.digest in fixed or y.old else D for y in right)
    delta = {-EPS,EPS}
    for atoms, offset in ((left,(Q(0),)*len(left)),(right,add)):
        for (x,a),(y,b) in combinations(zip(atoms,offset),2):
            if x.slope != y.slope:
                d = (y.intercept+b-x.intercept-a)/(x.slope-y.slope)
                if -EPS < d < EPS:
                    delta.add(d)
    candidates = []
    for d in sorted(delta):
        a,b = [[atom.price(d,z) for atom,z in zip(atoms,offset)]
               for atoms, offset in ((left,(Q(0),)*len(left)),(right,add))]
        for _,_,q in regions(cuts(left,a)|cuts(right,b)):
            candidates.append((a[winner(left,a,q)]-b[winner(right,b,q)],q,d))
    return min(candidates)


def inventory(index, u4):
    docs = json.loads(pinned(u4/"M05_U4","inputs.json"))
    sources = json.loads(index.read_bytes())
    original = {(e["revision"],e["path"]):(e["sha256"],e["blob"]) for e in docs}
    require(len(original)==len(docs)==42, "42 U4 input bindings")
    observed = {}
    locations = set()
    for entry in sources:
        rel = entry["archive_path"]
        require(rel not in locations and rel.startswith("sources/"), "inventory path")
        locations.add(rel)
        path = (index.parent / rel).resolve()
        require(path.is_relative_to(index.parent.resolve()), "inventory outside archive")
        content = path.read_bytes()
        digest = sha256(content).hexdigest()
        blob = sha1(f"blob {len(content)}\0".encode()+content).hexdigest()
        require((digest,blob)==(entry["sha256"],entry["blob"]), rel)
        key = entry["revision"],entry["path"]
        if key in original:
            require(entry["u4_input"] and original[key]==(digest,blob), rel)
            observed[key] = digest,blob
        else:
            require(not entry["u4_input"], rel)
    require(observed==original, "missing U4 input")
    return len(observed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base","sol","u4"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--selection",type=Path, help="HQ observed_9.json for the preliminary independent check")
    parser.add_argument("--inventory",type=Path)
    args = parser.parse_args()
    u4_inputs = inventory(args.inventory,args.u4) if args.inventory else None
    plan, atoms, cash = money(args.base,args.sol)
    if args.selection:
        selected = json.loads(args.selection.read_bytes())["fixed"]
    else:
        selected = json.loads(pinned(args.u4/"M05_U4","nine.json"))["fixed"]
        require(set(map(Q,selected.values()))=={Q(0)}, "nine design")
    observed = {a.digest:a.rights for a in atoms.values() if a.digest in selected}
    require(len(observed)==9 and sorted(observed.values())==[Q(0)]*7+[Q(".99"),Q("1.32")], "nine")
    if args.selection:
        require(observed=={k:Q(v) for k,v in selected.items()}, "observed nine")
    else:
        clauses = json.loads(pinned(args.u4/"M05_U4","result.json"))["clauses"]
        require(all(0 <= a.rights <= D for a in atoms.values()), "observed box")
        require(len(clauses)==10 and all(any(observed.get(h,D)<Q(v) for h,v in c["limits"].items())
                                      for c in clauses), "U4 strict clauses")
    rows, cert, worst = [],[],[]
    tied=0
    for origin in sorted({key.split("/")[0] for key in atoms}):
        for family,masks in plan["families"].items():
            groups = same_law(atoms,masks,origin)
            for group in groups:
                strict, both = rank_box(group)
                cert.extend(strict)
                tied+=both
            for interval, values in actual(groups):
                rows.append(dict(calendar=origin, family=family, q=interval, endpoints=values))
            worst.append((conditional(groups,observed),origin,family))
    all_losses = [row["endpoints"] for row in rows]
    require(len(rows)==14 and (len(cert),tied)==(427,5), "exact partitions")
    rights = [k for k,a in atoms.items() if a.rights>0]
    maxloss, maxkey = max((value[-1], key) for key,value in cash.items())
    print(json.dumps({
        "u4_inputs_verified":u4_inputs, "books":len(atoms), "pass":len(atoms), "trace_hashes":len({a.digest for a in atoms.values()}),
        "positive_R":len(rights), "max_R":max(a.rights for a in atoms.values()),
        "terminal_books_with_unsettled":sum(value[1]>0 for value in cash.values()),
        "R_accrued":sum(value[4] for value in cash.values()), "R_paid":sum(value[5] for value in cash.values()),
        "R_terminal_sum":sum(value[3] for value in cash.values()),
        "worst_loss":maxloss,"worst_key":maxkey,"slack":CAP-maxloss,
        "law_probability_strict_exceedance":{origin+"/"+family+"/"+method:(0,0)
             for origin,family in {(r["calendar"],r["family"]) for r in rows} for method in plan["methods"]},
        "rank_strict":len(cert),"rank_tied":tied,"min_gap":min(cert),
        "nine_positive":sum(v>0 for v in observed.values()),
        "conditional_min":min(worst), "full_min":min(r[2] for r in all_losses),
        "full_max":max(r[3] for r in all_losses),
        "partial_min":min(r[4] for r in all_losses), "partial_max":max(r[5] for r in all_losses),
        "segments":rows, "engine_calls":0,
    }, default=str,indent=2,sort_keys=True))


if __name__ == "__main__":
    main()
