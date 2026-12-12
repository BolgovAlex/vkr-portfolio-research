"""Audit P37-B2. Exact finite laws, no market inputs. Run from repository root."""
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product, combinations
from math import prod
from pathlib import Path
import json
from zipfile import ZipFile

if not __debug__:
    raise RuntimeError("Run without -O")

W, K, L = 100000, Q("1.0003"), 105
IDS, PACKS, MODELS = "CDZAB", ("CDZ", "CDA", "CDB"), "FHJ"
EPS = Q("1e-9")
HERE = Path(__file__).resolve().parent


def check_archive():
    manifest = json.loads((HERE / "inputs.json").read_bytes())
    files = manifest["original_files"]
    archive = HERE.parent / files[0]["path"]
    assert sha256(archive.read_bytes()).hexdigest() == files[0]["sha256"]
    with ZipFile(archive) as z:
        assert sorted(z.namelist()) == sorted(row["path"] for row in files[1:])
        for row in files[1:]:
            b = z.read(row["path"])
            assert len(b) == row["size"] and sha256(b).hexdigest() == row["sha256"]
            # A checkout can translate line endings. The archive is byte-exact.
            assert b.replace(b"\r\n", b"\n") == (HERE.parent / row["path"]).read_bytes().replace(b"\r\n", b"\n")
    print("Archive, 7 members and working texts OK")


def mean(values):
    seq = tuple(values)
    return sum(seq, Q(0)) / len(seq)


def dec(v):
    return D(v.numerator) / v.denominator


def logstr(ratio, n):
    with localcontext() as ctx:
        ctx.prec = 48
        return format(dec(ratio).ln() / n, ".15f")


def atom(paths):
    x, y = zip(*paths)
    assert min(x) > 0
    a = mean(x)
    b = mean(u*(u <= L) for u in x)
    f = mean(y) - K*a
    j = mean(v*(u <= L) for u, v in paths) - K*b
    h = b*f/a
    p = mean(u <= L for u in x)
    residual = mean(((u <= L)-b/a)*(v-K*u-u*f/a) for u, v in paths)
    assert j-h == residual == mean(v*(u <= L) for u, v in paths)-b*mean(y)/a
    assert h-f == (b-a)*f/a and j-f == (j-h)+(h-f)
    if not b:
        assert not p and h == j == 0
    elif b == a:
        assert p == 1 and f == h == j
    else:
        assert b/a < p and j-h == b*(j/b-f/a)
        assert (j == h) == (j/b == (f-j)/(a-b))
    return dict(a=a, b=b, F=f, H=h, J=j, p=p)


def audit(paths, packs, control, label, verbose=False):
    """Fixed mask, then min over masks. Independent ledger cross-check follows."""
    atoms = {i: atom(xy) for i, xy in paths.items()}
    masks = ("-", *paths)
    n = len(next(iter(paths.values())))
    assert all(len(xy) == n for xy in paths.values())
    raw, diff = {}, {}
    for q, m in product(packs, masks):
        row = {key: sum((atoms[i][key] for i in q if i != m), Q(0))
               for key in ("a", "b", *MODELS)}
        for rule in "FJ":
            gain = [sum((paths[i][k][1]-K*paths[i][k][0] for i in q if i != m
                         and (rule == "F" or paths[i][k][0] <= L)), Q(0)) for k in range(n)]
            assert mean(gain) == row[rule] and min(gain) > -W
            row["log"+rule] = prod((W+v)/W for v in gain)
        raw[q, m] = row
    for (q, m), v in raw.items():
        ref = raw[control, m]
        z = {key: v[key]-ref[key] for key in MODELS}
        for key in ("logF", "logJ"):
            z[key] = v[key]/ref[key]
        diff[q, m] = z
        delta = {i: q.count(i)-control.count(i) for i in paths if i != m}
        assert z["H"]-z["F"] == sum(d*(atoms[i]["b"]/atoms[i]["a"]-1)*atoms[i]["F"]
                                     for i, d in delta.items())
        assert z["J"]-z["H"] == sum(d*(atoms[i]["J"]-atoms[i]["b"]*atoms[i]["F"]/atoms[i]["a"])
                                     for i, d in delta.items())
    # This import only compares two fully computed sets of results.
    import independent
    other_masks, other_raw, other_diff, *_ = independent.tables(paths, packs, control)
    assert masks == other_masks and raw == other_raw and diff == other_diff
    scores, worst = {}, {}
    for q, rule in product(packs, MODELS):
        d = [(q.count(i)-control.count(i))*atoms[i][rule] for i in paths]
        vals = {m: diff[q, m][rule] for m in masks}
        worst[q, rule] = min(vals, key=vals.get)
        scores[q, rule] = min(vals.values())
        assert scores[q, rule] == sum(d)-max(0, *d)
    for q, (w, v) in product(packs, ("FH", "HJ", "FJ")):
        mw, mv = worst[q, w], worst[q, v]
        change = scores[q, v]-scores[q, w]
        lo = diff[q, mv][v]-diff[q, mv][w]
        hi = diff[q, mw][v]-diff[q, mw][w]
        assert lo <= change <= hi and hi-change == diff[q, mw][v]-scores[q, v]
    if verbose:
        print(label, "pack rule absolute_USD mask relative_USD mask absolute_log mask relative_log mask")
        for q, rule in product(packs, MODELS):
            cols = []
            for key, tab in product((rule, "log"+rule), (raw, diff)):
                if key == "logH":
                    continue
                m = min(masks, key=lambda a: tab[q, a][key])
                value = tab[q, m][key]
                cols.extend([logstr(value, n) if key.startswith("log") else str(dec(value)), m])
            print(label, q, rule, *cols)
    return atoms, raw, diff, scores, worst


def synthetic(world, variant="base"):
    idx = list(product((0, 1), (-1, 1) if variant == "wide" else (0,)))
    x = (104, 106) if world == "+" else (106, 104)
    series = {}
    for name in IDS:
        levels = []
        for i, sign in idx:
            if name in "CD":
                pair = 100, K*100
            elif variant == "size":
                u = (100, 110)[i]
                pair = dict(A=(u, Q("102.03")*u/105), B=(100, Q("101.53")),
                            Z=(100, (70, 110)[i]))[name]
            else:
                pair = x[i], dict(Z=(80, 98), A=(102+10*sign, 96+10*sign), B=(96, 106))[name][i]
            levels.append(pair)
        series[name] = levels
    paths = {i: [(u, Q(y*t, 100)) for (u, y), (t, _) in product(seq, repeat=2)]
             for i, seq in series.items()}
    returns = [[Q(series[i][k][1], 100)-1 for i in IDS] for k in range(len(idx))]
    return paths, returns


def choose(scores, rule, eligible):
    good = [q for q in eligible if scores[q, rule] > EPS]
    if not good:
        return "CDZ"
    best = max(scores[q, rule] for q in good)
    # One (T,R) bucket, then lexicographic lots in ID order.
    return min((q for q in good if best-scores[q, rule] <= EPS),
               key=lambda q: tuple(q.count(i) for i in IDS))


def five(world, variant="base"):
    paths, returns = synthetic(world, variant)
    label = variant + world
    atoms, raw, diff, scores, worst = audit(paths, PACKS, "CDZ", label, variant == "base")
    def variance(q):
        z = [mean(row[IDS.index(i)] for i in q) for row in returns]
        return sum((x-mean(z))**2 for x in z)/(len(z)-1)
    var = tuple(map(variance, PACKS))
    eligible = [q for q in PACKS if var[0]-variance(q) > Q("1e-15")]
    winners = {k: choose(scores, k, eligible) for k in MODELS}
    full = "".join(choose(scores, k, PACKS)[-1] for k in MODELS)
    actual = "".join(q[-1] for q in winners.values())
    print(label, "variances", *var, "F,H,J with/without gate", actual, full)
    if variant == "size":
        assert var == (Q(2,225), Q(11566801,22050000000), 0)
        assert all(v["J"] == v["H"] for v in atoms.values())
        assert [atoms["A"][k] for k in MODELS] == [Q("2.1"), 1, 1]
        assert actual == full == "ABB"
        return
    assert [scores[q, k] for k in MODELS for q in PACKS[1:]] == list(map(Q, (
        "-1.0815","1.0185","-.5356",".5044",*(("1.5344","-1.6156") if world == "+" else ("-1.6156",".5656")))))
    assert full == ("BBA" if world == "+" else "BBB")
    if variant == "wide":
        assert var == tuple(Q(a,270000) for a in (324,436,100))
        assert eligible == ["CDB"] and actual == ("BBZ" if world == "+" else "BBB")
        return atoms
    assert var == (Q(9,5000), Q(1,5000), Q(1,1800)) and actual == full
    for q in PACKS:
        assert raw[q, "-"]["b"] == 252 and raw[q, "-"]["a"] == 305
    for tab, key in product((raw, diff), ("F", "J", "logF", "logJ")):
        criterion = {q: min(tab[q,m][key] for m in ("-", *IDS)) for q in PACKS}
        assert [q for q in PACKS if criterion[q] == max(criterion.values())] == [winners[key[-1]]]
    for w, v in ("FH", "HJ", "FJ"):
        old, new = winners[w], winners[v]
        m = worst[old, w]
        fixed = diff[old, m][v]-diff[old, m][w]
        penalty = diff[old, m][v]-scores[old, v]
        benefit = scores[new, v]-scores[old, v]
        assert min(penalty, benefit) >= 0
        delta = scores[new, v]-scores[old, w]
        assert delta == fixed-penalty+benefit
        common = raw[new,"-"]["J"]-raw[old,"-"]["J"]
        print(label, w+"->"+v, "fixed, mask penalty, reselection, total, common J unmasked",
              *map(dec,(fixed,penalty,benefit,delta,common)))
    if world == "-":
        assert (worst["CDB","H"], worst["CDB","J"]) == ("Z","B")
        assert (raw["CDB","Z"]["b"],raw["CDB","B"]["b"]) == (252,200)
    return atoms, {key: tuple(row[v] for v in ("a","b","F","H")) for key,row in raw.items()}


def boundaries():
    for x in (100, 105, Q("105.01"), 106):
        d = atom([(x, 117)])
        assert d["b"] == x*(x <= L) and d["H"] == d["J"] == d["F"]*(x <= L)
    # Positive, negative and zero dependence, including F=0 but J != 0.
    for a, b in product(range(-4, 5), repeat=2):
        d = atom([(100, 100*K+a), (110, 110*K+b)])
        assert d["J"]-d["H"] == Q(11*a-10*b,42)
    paths = {"A": [(100, Q("103.03")), (110, Q("115.433"))],
             "B": [(100, Q("94.03")), (110, Q("111.833"))]}
    _, raw, diff, scores, worst = audit(paths, "AB", "B", "switch", True)
    assert [scores["A",k] for k in MODELS] == [Q("2.1"),1,Q("1.5")]
    assert [worst["A",k] for k in MODELS] == ["A","A","B"]
    assert [(raw["A",m]["b"],raw["B",m]["b"]) for m in "AB"] == [(0,50),(50,0)]
    changes = [diff["A",m]["J"]-diff["A",m]["H"] for m in "-AB"]
    assert changes == [Q("1.5"),2,Q("-0.5")] and Q("0.5") not in changes
    print("Limits, 81 dependence cases, mask switch OK")


def hq():
    packs = ["".join(q) for q in combinations("ABCD", 2)]
    for good in ("AC", "BD"):
        paths = {i: [(100, 110 if i in good else 90), (110, 90 if i in good else 110)]
                 for i in "ABCD"}
        _, raw, diff, scores, _ = audit(paths, packs, "AB", "HQ")
        for q in packs:
            assert raw[q,"-"]["F"] == Q("-10.063") and raw[q,"-"]["b"] == 100
            assert scores[q,"H"] == Q(50,105)*scores[q,"F"] <= 0
        for key in ("J","logJ"):
            d = {q:min(diff[q,m][key] for m in "-ABCD") for q in packs}
            assert [q for q in packs if d[q] == max(d.values())] == [good]
        assert scores[good,"J"] == Q("4.985")
        assert d[good] == Q("100019.94")/Q("100009.97")
        print("HQ", good, dec(scores[good,"J"]), logstr(d[good],2))


def main():
    check_archive()
    boundaries()
    hq()
    previous = None
    for world in "+-":
        atoms, signature = five(world)
        if previous:
            assert signature == previous
        previous = signature
        assert five(world, "wide") == atoms
    five("+", "size")
    print("P37-B2 OK. All mask rows agree exactly with independent ledger.")


if __name__ == "__main__":
    main()
