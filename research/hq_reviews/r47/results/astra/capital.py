"""Гарантия и парные разности на всем отрезке коэффициента удорожания"""

from fractions import Fraction as F
from itertools import combinations, pairwise, product

from source import MODELS, PAIRS, START, usd


def requirements(archive, delays):
    """Два ограничения на каждый общий сценарий. Сначала резерв, затем остаток"""
    result = {}
    for code in delays:
        books = {}
        for m in MODELS:
            c = archive.funding[m]
            paid = sum(e.amounts[m] for e, state in zip(archive.events, code, strict=True)
                       if state == "K" and e.due and e.due <= archive.signal)
            books[m] = ((c.first, 0), (c.debit + c.second - paid, c.first - c.debit))
        result[code] = books
    return result


def value(line, x):
    return line[0] + x * line[1]


def cross(lines, left, right):
    for (a, b), (c, d) in combinations(set(lines), 2):
        if b != d:
            x = F(c - a, b - d)
            if left < x < right:
                yield x


def active(books, model, x):
    levels = books[model]
    top = max(value(line, x) for line in levels)
    return [(model + str(j), line) for j, line in enumerate(levels, 1) if value(line, x) == top]


def candidates(scenarios, curve, x):
    for code, books in scenarios.items():
        if curve == "G":
            for m in MODELS:
                for name, line in active(books, m, x):
                    yield code + ":" + name, line
        else:
            i, j = curve.split("-")
            for (p, a), (q, b) in product(active(books, i, x), active(books, j, x)):
                yield code + ":" + p + "-" + q, (a[0] - b[0], a[1] - b[1])


def evaluate(scenarios, curve, pick, x):
    pool = list(candidates(scenarios, curve, x))
    end = pick(value(line, x) for _, line in pool)
    winners = [(name, line) for name, line in pool if value(line, x) == end]
    return end, winners[0][1], "|".join(name for name, _ in winners)


def pieces(scenarios, curve, pick):
    ref = START if curve == "G" else 0
    cuts = {F(0), F(1)}
    for books in scenarios.values():
        for lines in books.values():
            cuts.update(cross(lines, 0, 1))
    for l, r in pairwise(sorted(cuts)):
        lines = {line for _, line in candidates(scenarios, curve, (l + r) / 2)}
        cuts.update(cross(lines | {(ref, 0)}, l, r))

    points = sorted(cuts)
    spans = []
    for j, l in enumerate(points):
        for r in points[j:j+2]:
            end, line, witnesses = evaluate(scenarios, curve, pick, (l + r) / 2)
            relation = "EQ" if end == ref else "LT" if end < ref else "GT"
            signature = line, relation, witnesses
            if spans and signature == spans[-1][-1]:
                spans[-1][1] = r
                spans[-1][3] = l == r
            else:
                spans.append([l, r, l == r, l == r, signature])
    for l, r, lc, rc, (line, relation, witnesses) in spans:
        if l == r and relation == "EQ":
            line = ref, 0
        yield dict(x_left=str(l), x_right=str(r), left_closed=int(lc), right_closed=int(rc),
                   intercept_usd=usd(line[0]), slope_usd=usd(line[1]), relation=relation,
                   witnesses=witnesses)


def capital_tables(archive, codes):
    lines = requirements(archive, [s for s in codes if "O" not in s])
    anchors, segments = [], []
    for k in range(4):
        subset = {s: books for s, books in lines.items() if s.count("D") <= k}
        for price, x in (("ARCHIVE", 0), ("LIMIT", 1)):
            minimum, _, _ = evaluate(subset, "G", max, x)
            anchors.append(dict(price=price, budget=k, minimum_usd=usd(minimum),
                                buffer_usd=usd(START - minimum)))
        for curve in ("G", *PAIRS):
            for pick in ((max,) if curve == "G" else (min, max)):
                for row in pieces(subset, curve, pick):
                    segments.append(dict(curve=curve, bound=pick.__name__.upper(), budget=k, **row))
    return dict(guarantee=anchors, pieces=segments)
