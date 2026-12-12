"""Exact P37-B3 partition. No market data or numerical root finding."""
from dataclasses import dataclass
from fractions import Fraction as Q
from hashlib import sha256
from itertools import combinations, product
from pathlib import Path
from statistics import variance
import json

if not __debug__:
    raise RuntimeError("Run without -O")

EPS = Q(1, 10**9)
IDS = "CDZAB"  # ascending ID order, not alphabetical order
REF = "CDZ"
PACKS = ("CDA", "CDB")
K = Q("1.0003")
ROOT = Path(__file__).resolve().parent.parent


def check_inputs():
    manifest = json.loads((ROOT / "P37_B3/inputs.json").read_bytes())
    for item in manifest["inputs"]:
        if item["path"].startswith("P37_B2/"):
            data = (ROOT / item["path"]).read_bytes()
            # Some Git checkouts expand LF into CRLF.
            assert item["sha256"] in {sha256(s).hexdigest() for s in
                                      (data, data.replace(b"\r\n", b"\n"))}, item["path"]


@dataclass(frozen=True)
class Line:
    a: Q
    b: Q

    def __call__(self, t):
        return self.a + self.b*t

    def __sub__(self, other):
        return Line(self.a-other.a, self.b-other.b)


@dataclass(frozen=True)
class State:
    masks: tuple  # all minimizers, canonical mask first
    eligible: tuple
    leaders: tuple
    band: tuple
    winner: str
    fallback: bool


def lines_from_effects(names, effects):
    """effects[q][i] contains signed per-name (H, J) contributions vs its own M(q)."""
    rows = {}
    for q, d in effects.items():
        assert len(names) == len(d)
        h, j = (sum(x[k] for x in d) for k in range(2))
        rows[q] = {"-": Line(h, j-h)}
        for name, (u, v) in zip(names, d, strict=True):
            rows[q][name] = Line(h-u, j-v-(h-u))
    return rows


def events(rows):
    """All potential events, including inactive lines. Coincident lines stay in rows."""
    roots = {Q(0), Q(1)}

    def cut(line, levels):
        if line.b:
            for c in levels:
                t = Q(c-line.a, line.b)
                if 0 < t < 1:
                    roots.add(t)

    for masks in rows.values():
        for line in masks.values():
            cut(line, (EPS,))
        for u, v in combinations(masks.values(), 2):
            cut(u-v, (0,))
    for first, second in combinations(rows.values(), 2):
        for u, v in product(first.values(), second.values()):
            cut(u-v, (-EPS, 0, EPS))
    return sorted(roots)


def state(rows, keys, t, side=0, fallback=REF):
    """side 0 is the point. +/-1 compares value and inward slope lexicographically."""
    assert side in (-1, 0, 1)
    masks, scores = [], {}
    for q, group in rows.items():
        pairs = {m: (line(t), side*line.b) for m, line in group.items()}
        scores[q] = min(pairs.values())
        masks.append((q, tuple(m for m in pairs if pairs[m] == scores[q])))
    eligible = tuple(q for q in rows if scores[q] > (EPS, 0))
    leaders = band = ()
    if eligible:
        a, b = max(scores[q] for q in eligible)
        leaders = tuple(q for q in eligible if scores[q] == (a, b))
        band = tuple(q for q in eligible if scores[q] >= (a-EPS, b))
    return State(tuple(masks), eligible, leaders, band,
                 min(band, key=keys.get) if band else fallback, not band)


def partition(rows, keys):
    roots = events(rows)
    cells = []
    for i, t in enumerate(roots):
        cells.append((t, t, state(rows, keys, t)))
        if i+1 < len(roots):
            u = roots[i+1]
            middle = state(rows, keys, (t+u)/2)
            assert middle == state(rows, keys, t, 1) == state(rows, keys, u, -1)
            cells.append((t, u, middle))
    return cells


def runs(cells, projection):
    answer = []
    for a, b, s in cells:
        value = projection(s)
        if answer and answer[-1][-1] == value:
            answer[-1][1] = b
            answer[-1][3] = (a == b)
        else:
            answer.append([a, b, a == b, a == b, value])
    return answer


def interval(run):
    a, b, left, right, _ = run
    if a == b:
        return "{" + str(a) + "}"
    return ("[" if left else "(") + str(a) + "," + str(b) + ("]" if right else ")")


def model(first, levels):
    """One start and one independent tail. Current marks are 100 for all names."""
    units = list(product((0, 1), repeat=5))
    mark = lambda v: 100*sum(v)
    cap = Q(3, 4)*500
    ref = max((v for v in units if mark(v) <= cap), key=lambda v: (mark(v), v))
    slack = (mark(ref)*100*2//100)/Q(100)
    lots = {}
    for v in units:
        if not mark(ref)-slack <= mark(v) <= mark(ref) or 105*K*sum(v) > 100000:
            continue
        if all(abs(mark(v[s])-mark(ref[s])) <= slack for s in (slice(2), slice(2, 5))):
            lots["".join(i for i, x in zip(IDS, v) if x)] = v
    assert len(units) == 32 and slack == 6 and set(lots) == {REF, *PACKS}
    assert {(mark(v), K*105*sum(v)) for v in lots.values()} == {(300, Q("315.0945"))}
    control = min(lots, key=lambda q: (sum(abs(u-v) for u,v in zip(ref, lots[q])), lots[q]))
    assert control == REF and lots[control] == ref
    p21 = {"C": (100*K,)*2, "D": (100*K,)*2, **levels}
    risk = {q: variance([sum(Q(p21[i][s], 300) for i in q)-1 for s in (0,1)]) for q in lots}
    assert {q for q in lots if risk[control]-risk[q] > Q("1e-15")} == set(PACKS)
    keys = {q: (-mark(v), K*105*sum(v), v) for q,v in lots.items() if q != control}
    end = {}
    for i in IDS:
        x = (100, 100) if i in "CD" else first
        paths = [(x[s], p21[i][s]*Q(x[u],100)) for s,u in product((0,1), repeat=2)]
        a = Q(sum(z for z,_ in paths), 4)
        b = Q(sum(z for z,_ in paths if z <= 105), 4)
        f = sum(y-K*z for z,y in paths)/4
        j = sum((y-K*z for z,y in paths if z <= 105), Q(0))/4
        end[i] = (b*f/a, j)
    effects = {q: [tuple((lots[q][k]-ref[k])*v for v in end[i])
                   for k,i in enumerate(IDS)] for q in PACKS}
    return lines_from_effects(IDS, effects), keys, end, risk


def world(sign):
    assert sign in "+-" and len(sign) == 1
    return model((104,106) if sign == "+" else (106,104),
                 {"Z": (80,98), "A": (102,96), "B": (96,106)})


def fixture(a, b):
    """Encode arbitrary (H,J) pairs on A and B in a four-path example."""
    def solve(pair):
        h, j = pair
        return (Q(100,105)*(100*K+2*j), Q(100,105)*(110*K+2*(Q("2.1")*h-j)))
    result = model((100,110), {"Z": (70,110), "A": solve(a), "B": solve(b)})
    assert result[2]["A"] == a and result[2]["B"] == b
    return result


def detail(rows, t, s):
    parts = []
    for q, masks in s.masks:
        parts.append(q+"="+str(rows[q][masks[0]](t))+"@"+"/".join(masks))
    return " ".join(parts) + " -> " + s.winner + ("[S]" if s.fallback else "")


def verify_world(sign):
    rows, keys, end, risk = world(sign)
    cells = partition(rows, keys)
    print("world", sign, "H,J", " ".join(f"{i}={h},{j}" for i,(h,j) in end.items()))
    print("risk", *(str(risk[q]) for q in (REF, *PACKS)))
    print("events", *(str(x) for x in events(rows)))
    print("cells", len(cells))
    for title, projection in (("choice", lambda s:s.winner),
                              ("masks", lambda s:s.masks)):
        for run in runs(cells, projection):
            print(title, interval(run), run[-1])
    choices = runs(cells, lambda s:s.winner)
    if sign == "+":
        l, r, tie = Q(504399999,2120000000), Q(535600001,2070000000), Q(104,419)
        assert choices == [[0,l,True,False,"CDB"],[l,r,True,True,REF],[r,1,False,True,"CDA"]]
        assert rows["CDB"]["Z"](l) == rows["CDA"]["Z"](r) == EPS
        assert rows["CDB"]["Z"](tie) == rows["CDA"]["Z"](tie) == Q(-22841,1047500)
        assert all(dict(s.masks) == {"CDA": ("Z",), "CDB": ("Z",)} for _,_,s in cells)
        probes = [Q(0), l, tie, Q(1,4), r, Q(1)]
        assert [rows[q]["Z"](Q(1,4)) for q in PACKS] == [Q("-.0181"),Q("-.0256")]
        assert state(rows,keys,Q(1,4)).fallback
    else:
        z = Q(6539,10375)
        assert choices == [[0,1,True,True,"CDB"]]
        assert rows["CDB"]["B"](z) == rows["CDB"]["Z"](z) == Q(1285011,518750)
        for a,b,s in cells:
            t = (a+b)/2
            assert dict(s.masks)["CDA"] == ("Z",)
            assert dict(s.masks)["CDB"] == (("Z",) if t < z else ("B",) if t > z else ("Z","B"))
        probes = [Q(0),Q(1,4),z,Q(1)]
    for t in probes:
        print("probe",t,detail(rows,t,state(rows,keys,t)))
    for t,side in ((0,1),(1,-1)):
        assert state(rows,keys,t) == state(rows,keys,t,side)
    return cells


def diagnostics():
    half = Q(1,2)
    for name, a, b in (
        ("singleton", (EPS-half,EPS+half),(EPS+half,EPS-half)),
        ("positive", (Q(2),Q(1)),(Q(1),Q(2))),
        ("end", (Q(1),EPS), (Q(0),Q(0))),
        ("coincident", (Q(1),Q(1)),(Q(1),Q(1)))):
        rows, keys, _, risk = fixture(a,b)
        cells = partition(rows,keys)
        choices = runs(cells, lambda s:s.winner)
        print(name, "risk", *(str(risk[q]) for q in (REF, *PACKS)))
        print(name, *(interval(v)+"="+v[-1] for v in choices))
        if name == "singleton":
            assert choices == [[0,half,True,False,"CDB"],[half,half,True,True,REF],
                               [half,1,False,True,"CDA"]]
            assert state(rows, keys, half).eligible == ()
        if name == "positive":
            t = (1-EPS)/2
            assert choices == [[0,t,True,False,"CDA"],[t,1,True,True,"CDB"]]
            assert state(rows,keys,t).leaders == ("CDA",)
            assert state(rows,keys,t).band == state(rows,keys,half).leaders == PACKS
            assert state(rows,keys,half).winner == "CDB"
        if name == "end":
            assert choices == [[0,1,True,False,"CDA"],[1,1,True,True,REF]]
            assert state(rows,keys,1).fallback and not state(rows,keys,1,-1).fallback
        if name == "coincident":
            assert choices == [[0,1,True,True,"CDB"]]
            assert all(s.leaders == PACKS for _,_,s in cells)
    # Unit examples at the level of signed contributions, no P27 feasibility claim.
    a,b,c = "left","right","point"
    effects = {k: [(Q(5),Q(5)),pair] for k,pair in
               [(a,(1+half,half)),(b,(half,1+half)),(c,(1-EPS,1-EPS))]}
    rows = lines_from_effects("XY", effects)
    keys = {c:(-300,310,(0,)),b:(-300,310,(1,)),a:(-300,310,(2,))}
    choices = runs(partition(rows,keys), lambda s:s.winner)
    assert [half,half,True,True,c] in choices
    print("positive singleton", *(interval(r)+"="+r[-1] for r in choices))
    assert state(rows,{a:(-301,315),b:(-300,310),c:(-300,309)},half).winner == a
    assert state(rows,{a:(-300,313),b:(-300,310),c:(-300,311)},half).winner == b
    # Pairwise chaining is invalid: middle is close to both but c is outside the band.
    levels = (1, 1-EPS, 1-2*EPS)
    ladder = lines_from_effects("XY",{k:[(5,5),(v,v)] for k,v in zip((a,b,c),levels)})
    assert state(ladder,keys,half).band == (a,b) and state(ladder,keys,half).winner == b
    zero = lines_from_effects("XY",{a:[(0,0),(0,0)]})
    assert state(zero,keys,0).masks == ((a,("-","X","Y")),)
    assert state({}, {}, 0).fallback
    print("priority T,R,lots, nontransitive band, null mask and empty set OK")


if __name__ == "__main__":
    check_inputs()
    for sign in "+-":
        verify_world(sign)
    diagnostics()
    print("P37-B3 exact partition OK")
