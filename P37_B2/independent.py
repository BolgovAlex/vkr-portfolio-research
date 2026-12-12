"""Независимый перебор P37-B2. Только синтетика, Python >= 3.11, без файлов данных."""

from decimal import Decimal, localcontext
from fractions import Fraction as Q
from itertools import combinations, product
from math import prod
from statistics import mean, variance

W, S, L, K = 100000, 100, 105, Q("1.0003")
EPS = Q("1e-9")
MONEY = ("F", "H", "J")
LOGS = ("logF", "logJ")  # H не задает закона капитала


def atom(paths):
    """Равные вероятности. Независимая сверка через меру с весами X."""
    xs = [x for x, _ in paths]
    a = mean(xs)
    b = mean([x if x <= L else Q(0) for x in xs])
    f = mean([y - K*x for x, y in paths])
    j = mean([y - K*x if x <= L else Q(0) for x, y in paths])
    w = [x / sum(xs) for x in xs]
    r = [y/x - K for x, y in paths]
    rate = sum(p*z for p, z in zip(w, r))
    filled = sum(p for p, x in zip(w, xs) if x <= L)
    h = b*rate
    cov = sum(p*(int(x <= L)-filled)*(z-rate) for p, x, z in zip(w, xs, r))
    assert h == b*f/a and j-h == a*cov and h-f == (b-a)*rate
    if b:
        selected = sum(p*z for p, z, x in zip(w, r, xs) if x <= L)/filled
        assert selected == j/b and j-h == b*(selected-f/a)
    else:
        assert j == h == 0
    if b == a:
        assert j == h == f
    return dict(a=a, b=b, F=f, H=h, J=j)


def ledger(paths, q, mask, forced):
    """Деньги и оценка всей книги по каждому пути, отмена общая до пути."""
    wealth = []
    for row in zip(*paths.values(), strict=True):
        state = dict(zip(paths, row))
        bought = [i for i in q if i != mask and (forced or state[i][0] <= L)]
        cash = W - K*sum(state[i][0] for i in bought)
        total = cash + sum(state[i][1] for i in bought)
        assert cash >= 0 and total > 0
        wealth.append(total)
    return wealth


def logmean(ratio, n):
    with localcontext() as ctx:
        ctx.prec = 48
        return (Decimal(ratio.numerator)/ratio.denominator).ln()/n


def tables(raw, packs, control):
    paths = {i: [(Q(x), Q(y)) for x, y in xy] for i, xy in raw.items()}
    atoms = {i: atom(xy) for i, xy in paths.items()}
    masks = ("-", *paths)
    absolute, paired = {}, {}
    for q, m in product(packs, masks):
        row = {k: sum((atoms[i][k] for i in q if i != m), Q(0))
               for k in ("a", "b", *MONEY)}
        for key in ("F", "J"):
            wealth = ledger(paths, q, m, key == "F")
            assert mean(wealth) - W == row[key]
            row["log"+key] = prod(u/W for u in wealth)
        absolute[q, m] = row
    for (q, m), v in absolute.items():
        base = absolute[control, m]
        d = {k: v[k] - base[k] for k in MONEY}
        d.update({k: v[k]/base[k] for k in LOGS})
        paired[q, m] = d
        for left, right in (("H", "F"), ("J", "H"), ("J", "F")):
            assert d[left] - d[right] == sum(
                (q.count(i)-control.count(i)) * (atoms[i][left]-atoms[i][right])
                for i in paths if i != m)
    # Точный порядок средних логов совпадает с порядком произведений.
    def minima(table):
        return {q: {k: min(table[q, m][k] for m in masks) for k in MONEY + LOGS}
                for q in packs}

    return masks, absolute, paired, minima(absolute), minima(paired)


def print_table(title, masks, packs, table, worst, n, keys):
    print(title, "pack mask", *keys)
    for q in packs:
        for m in (*masks, "min"):
            row = worst[q] if m == "min" else table[q, m]
            print(q, m, *(f"{logmean(row[k], n):.13e}" if k in LOGS and row[k] != 1
                          else "0" if k in LOGS else str(row[k]) for k in keys))


def limits():
    for x, expected in ((106, 0), (105, 105), (100, 100)):
        v = atom([(Q(x), Q(117))])
        assert v["b"] == expected
        assert v["J"] == v["H"] == (v["F"] if expected else 0)
    print("b=0, X=L, X<L OK")


def switch():
    paths = {"A": [(100, "103.03"), (110, "115.433")],
             "B": [(100, "94.03"), (110, "111.833")]}
    masks, abs_, pair, _, worst = tables(paths, ["A", "B"], "B")
    values = [pair["A", m] for m in masks]
    by_mask = [tuple(row[k] for k in MONEY) for row in values]
    assert by_mask == [(Q("6.3"), 3, Q("4.5")), (Q("2.1"), 1, 3), (Q("4.2"), 2, Q("1.5"))]
    print("switch mask F H J H-F J-H b(q) b(M)")
    for m, (f, h, j) in zip(masks, by_mask):
        print(m, f, h, j, h-f, j-h, abs_["A", m]["b"], abs_["B", m]["b"])
    arg = [min(masks, key=lambda m: pair["A", m][k]) for k in MONEY]
    assert arg == ["A", "A", "B"]
    assert [(abs_["A", m]["b"], abs_["B", m]["b"]) for m in arg] == [
        (0, 50), (0, 50), (50, 0)]
    f, h, j = (worst["A"][k] for k in MONEY)
    assert j-f == (j-h)+(h-f) == Q("-0.6")
    assert j-h == Q("0.5") and j-h not in [u-v for _, v, u in by_mask]
    assert min(u-v for _, v, u in by_mask)+min(v-w for w, v, _ in by_mask) != j-f
    print("worst", *arg, f, h, j, "differences", h-f, j-h, j-f)


def choose(scores, packs, ids, fallback):
    eligible = [q for q in packs if scores[q] > EPS]
    if not eligible:
        return fallback
    top = max(scores[q] for q in eligible)
    return min((q for q in eligible if top-scores[q] <= EPS),
               key=lambda q: (-S*len(q), K*L*len(q), tuple(q.count(i) for i in ids)))


def five():
    ids = "CDZAB"
    universe = ["".join(i for i, bit in zip(ids, bits) if bit)
                for bits in product(range(2), repeat=len(ids))]
    target = Q(3, 4)*len(ids)*S
    native = max((q for q in universe if S*len(q) <= target),
                 key=lambda q: (len(q), tuple(q.count(i) for i in ids)))
    tol = Q("0.02")*S*len(native)
    groups = ids[:2], ids[2:]
    packs = [q for q in universe if 0 <= S*(len(native)-len(q)) <= tol
             and K*L*len(q) <= W and all(
                 S*abs(sum(q.count(i)-native.count(i) for i in g)) <= tol for g in groups)]
    control = min(packs, key=lambda q: len(set(q)^set(native)))
    assert len(universe) == 32 and target == 375 and native == control == "CDZ"
    assert set(packs) == {"CDZ", "CDA", "CDB"} and K*L*3 == Q("315.0945")
    p21 = {"C": [Q("100.03")]*2, "D": [Q("100.03")]*2,
           "Z": [80, 98], "A": [102, 96], "B": [96, 106]}
    risk = {q: variance([sum(Q(p21[k][s])/S-1 for k in q)/len(q)
                         for s in (0, 1)]) for q in packs}
    assert risk == {"CDZ": Q(9, 5000), "CDA": Q(1, 5000), "CDB": Q(1, 1800)}
    filtered = [q for q in packs if risk[control]-risk[q] > Q("1e-15")]
    assert set(filtered) == {"CDA", "CDB"}
    print("5 names, 32 vectors, variance ddof=1", risk)
    previous = None
    for world, x, expected in (("+", (104, 106), "CDA"), ("-", (106, 104), "CDB")):
        paths = {k: [(100, Q("100.03"))]*4 for k in "CD"}
        for k in "ZAB":
            paths[k] = [(x[i], Q(p21[k][i]*x[t], S)) for i, t in product(range(2), repeat=2)]
        masks, abs_, pair, v, d = tables(paths, packs, control)
        assert all(abs_[q, "-"]["b"] == 252 and abs_[q, "-"]["a"] == 305 for q in packs)
        signature = {(q, m): tuple(abs_[q, m][k] for k in ("a", "b", "F", "H"))
                     for q, m in product(packs, masks)}
        if previous is not None:
            assert signature == previous
        previous = signature
        net = ("-10.0156", "1.5344", "-1.6156") if world == "+" else ("-0.5656", "-1.6156", "3.6344")
        for key, values in (("F", ("-11.5815", "-1.0815", "1.0185")), ("J", net)):
            assert [abs_[q, "-"][key] for q in ("CDZ", "CDA", "CDB")] == list(map(Q, values))
        print_table(world+" absolute", masks, packs, abs_, v, 4, MONEY+LOGS)
        print_table(world+" paired", masks, packs, pair, d, 4, MONEY+LOGS)
        for tab in (v, d):
            for key in ("J", "logJ"):
                assert [q for q in packs if tab[q][key] == max(tab[i][key] for i in packs)] == [expected]
        for k, wanted in zip(MONEY, [("-1.0815", "1.0185"), ("-0.5356", "0.5044"),
                                     ("1.5344", "-1.6156") if world == "+" else ("-1.6156", "0.5656")]):
            assert [d[q][k] for q in ("CDA", "CDB")] == list(map(Q, wanted))
        winners = []
        for k in MONEY:
            scores = {q: d[q][k] for q in packs}
            winner = choose(scores, filtered, ids, native)
            assert winner == choose(scores, packs, ids, native)
            winners.append(winner)
        assert winners == ["CDB", "CDB", expected]
        f, h, j = [d[q][k] for q, k in zip(winners, MONEY)]
        assert (h-f)+(j-h) == j-f
        print(world, "F H J, with and without filter", *winners, "score changes", h-f, j-h, j-f)
        # При переотборе все три пакета реально проходят один закон J.
        for m in masks:
            uf, uh, uj = [ledger(paths, q, m, False) for q in winners]
            for a, b, c in zip(uf, uh, uj):
                assert c-a == (c-b)+(b-a) and c/a == (c/b)*(b/a)
        print(world, "common J tape, delta NAV, mean log ratio without mask")
        for left, right in ((1, 0), (2, 1), (2, 0)):
            u, z = (abs_[winners[i], "-"] for i in (left, right))
            print(u["J"]-z["J"], logmean(u["logJ"]/z["logJ"], 4))


def headquarters():
    packs = ["".join(pair) for pair in combinations("ABCD", 2)]
    for good in ("AC", "BD"):
        paths = {i: list(zip((100, 110), (110, 90) if i in good else (90, 110))) for i in "ABCD"}
        masks, abs_, _, _, d = tables(paths, packs, "AB")
        assert len(packs) == 6 and len(masks) == 5
        for q in packs:
            assert len(q)*S == 200 and len(q)*K*L == Q("210.063")
            assert abs_[q, "-"]["b"] == 100 and abs_[q, "-"]["F"] == Q("-10.063")
        for key in ("J", "logJ"):
            assert [q for q in packs if d[q][key] == max(d[i][key] for i in packs)] == [good]
        assert d[good]["J"] == Q("4.985")
        assert d[good]["logJ"] == Q("100019.94")/Q("100009.97")
        print("HQ", good, d[good]["J"], logmean(d[good]["logJ"], 2))


def original_small():
    ab = {"A": [(100, 102), (110, 98)], "B": [(100, 98), (110, 102)]}
    masks, a, r, v, d = tables(ab, ["A", "B"], "B")
    assert [r["A", m]["J"] for m in masks] == [2, Q("1.015"), Q("0.985")]
    assert d["A"]["logJ"] == Q("100001.97")/W and v["A"]["logJ"] == 1
    print_table("two states absolute", masks, "AB", a, v, 2, MONEY+LOGS)
    print_table("two states paired", masks, "AB", r, d, 2, MONEY+LOGS)
    three = {"A": [(100, 102), (110, "107.8"), (120, 120)],
             "B": [(100, 100), (110, "112.2"), (120, "117.6")]}
    masks, a, r, _, d = tables(three, ["A", "B"], "B")
    assert all(a[q, "-"]["b"] == Q(100, 3) and a[q, "-"]["F"] == Q(-299, 3000) for q in "AB")
    assert [r["A", m]["J"] for m in masks] == [Q(2, 3), Q(1, 100), Q(197, 300)]
    assert d["A"]["logJ"] == W/Q("99999.97")
    print("three states", d["A"]["J"], logmean(d["A"]["logJ"], 3))
    xy = {"A": [(100, "120.03"), (100, "80.03")], "B": [(100, "80.03"), (100, "120.03")]}
    _, _, _, v, d = tables(xy, ["AB", "AA"], "AA")
    assert v["AB"]["logJ"] == d["AB"]["logJ"] == 1-Q(20, W)**2
    assert v["AA"]["logJ"] == 1-Q(40, W)**2
    assert v["AB"]["logJ"] > v["AA"]["logJ"] and d["AB"]["logJ"] < d["AA"]["logJ"]
    print("absolute log prefers AB, paired log prefers AA")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    limits()
    switch()
    original_small()
    five()
    headquarters()
    print("independent P37-B2 OK")
