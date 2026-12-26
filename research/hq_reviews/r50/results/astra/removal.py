"""Исключение только вкладов. Интервалы индексов записаны как (a,b]"""

from dataclasses import dataclass
from fractions import Fraction as F
from itertools import combinations, product
from math import comb, prod

from series import bp, factors, ratio, sign
from source import PAIRS, require

SCHEMES = ("ANY", "ONE", "UP_TO_TWO")
COMMON = ("ONE", "EXACTLY_TWO", "UP_TO_TWO")


def periods(steps):
    blocks = []
    for t in sorted(steps):
        if blocks and blocks[-1][1] == t-1:
            blocks[-1] = (blocks[-1][0], t)
        else:
            blocks.append((t-1, t))
    return tuple(blocks)


def dates(days, blocks):
    return "|".join(days[b] if b == a+1 else days[a+1]+".."+days[b] for a, b in blocks)


def patterns(n):
    yield ()
    for a, b in combinations(range(n+1), 2):
        if b-a < n:
            yield ((a, b),)
    for a, b, c, d in combinations(range(n+1), 4):
        yield ((a, b), (c, d))


def count(n, k, scheme):
    if scheme == "ANY":
        return comb(n, k)
    one = n-k+1 if k else 1
    two = (k-1) * comb(n-k+1, 2) if k >= 2 else 0
    return {"ONE": one, "EXACTLY_TWO": two, "UP_TO_TWO": one+two}[scheme]


def ranking(bh, hm):
    # Нормируем три накопленных множителя к H
    scores = {"B": bh, "H": F(1), "M": 1/hm}
    return ">".join("=".join(m for m in scores if scores[m] == x)
                    for x in sorted(set(scores.values()), reverse=True))


@dataclass
class Bounds:
    low: tuple | None = None
    high: tuple | None = None
    tie: tuple | None = None

    def add(self, r, blocks):
        if self.low is None or r < self.low[0]:
            self.low = r, blocks
        if self.high is None or r > self.high[0]:
            self.high = r, blocks
        if r == 1 and self.tie is None:
            self.tie = blocks


def arbitrary(w, free):
    """Для равенства остаются только свободные группы индикаторов"""
    f = factors(w)
    n = len(f)
    bins = [Bounds() for _ in range(n)]
    for reverse in (True, False):
        sorted_steps = sorted(f, key=f.__getitem__, reverse=reverse)
        r = w[-1]
        for k in range(n):
            bins[k].add(r, periods(sorted_steps[:k]))
            r /= f[sorted_steps[k]]
    # Внутри (a,b] все e одинаковы. После последней свободной границы e = 0
    for flags in product((0, 1), repeat=len(free)):
        if not any(flags):
            continue
        kept, r, a = set(), F(1), 0
        for b, keep in zip(free, flags, strict=True):
            if keep:
                kept.update(range(a+1, b+1))
                r *= w[b]/w[a]
            a = b
        if r == 1:
            bins[n-len(kept)].tie = periods(f.keys() - kept)
    return bins


@dataclass
class Order:
    total: int = 0
    example: tuple | None = None

    def visit(self, k, blocks, ratios):
        self.total += 1
        if self.example is None or k < self.example[0]:
            self.example = k, blocks, ratios


def blocks_all(levels):
    n = len(levels["B-H"])-1
    bins = {(p, s): [Bounds() for _ in range(n)] for p in PAIRS for s in SCHEMES[1:]}
    stats = {s: {} for s in COMMON}
    totals = {s: [0]*n for s in COMMON}
    one = {(a, b): tuple(levels[p][a]/levels[p][b] for p in PAIRS)
           for a, b in combinations(range(n+1), 2)}
    full = tuple(levels[p][-1] for p in PAIRS)
    for blocks in patterns(n):
        k = sum(b-a for a, b in blocks)
        ratios = full
        for block in blocks:
            ratios = tuple(x*y for x, y in zip(ratios, one[block], strict=True))
        order = ranking(ratios[0], ratios[1])
        for scheme in ("EXACTLY_TWO" if len(blocks) == 2 else "ONE", "UP_TO_TWO"):
            totals[scheme][k] += 1
            # В порядках ONE означает ровно один непустой блок
            if k or scheme == "UP_TO_TWO":
                if order not in stats[scheme]:
                    stats[scheme][order] = Order()
                stats[scheme][order].visit(k, blocks, ratios)
            if scheme != "EXACTLY_TWO":
                for p, r in zip(PAIRS, ratios, strict=True):
                    bins[p, scheme][k].add(r, blocks)
    for s in COMMON:
        require(totals[s] == [count(n, k, s) for k in range(n)], s)
    return bins, stats


def deletion_rows(days, levels, bins):
    n = len(days)-1
    for p in PAIRS:
        initial = sign(levels[p][-1])
        require(initial != 0, (p, "WHOLE equality"))
        for scheme in SCHEMES:
            entries = bins[p, scheme]
            equal = next((k for k, item in enumerate(entries) if item.tie is not None), None)
            changed = []
            for item in entries:
                end = item.low if initial > 0 else item.high
                changed.append(sign(end[0]) == -initial)
            reverse = changed.index(True) if any(changed) else None
            for k, item in enumerate(entries):
                lo, a = item.low
                hi, b = item.high
                yield dict(pair=p, scheme=scheme, k=k, sets=count(n, k, scheme),
                           min_ratio=ratio(lo), min_bp=bp(lo), min_removed=dates(days, a),
                           max_ratio=ratio(hi), max_bp=bp(hi), max_removed=dates(days, b),
                           equal=int(item.tie is not None), equal_removed=dates(days, item.tie or ()),
                           reversal=int(changed[k]),
                           min_equal_k=equal if equal is not None else "IMPOSSIBLE",
                           min_reversal_k=reverse if reverse is not None else "IMPOSSIBLE")


def order_rows(days, stats, original):
    leader = original.split(">")[0]
    for scheme in COMMON:
        for ranking_text, info in sorted(stats[scheme].items()):
            k, blocks, ratios = info.example
            first = ranking_text.split(">")[0].split("=")
            row = dict(scheme=scheme, ranking=ranking_text, sets=info.total,
                       min_k=k, removed=dates(days, blocks), top_tie=int(len(first) > 1),
                       overtaken=int(leader not in first))
            for p, r in zip(PAIRS, ratios, strict=True):
                key = p.replace("-", "").lower()
                row[key+"_ratio"] = ratio(r)
                row[key+"_bp"] = bp(r)
            yield row


def leader_rows(orders, original):
    for scheme in COMMON:
        for goal in ("TOP_TIE", "OVERTAKEN"):
            candidates = [r for r in orders if r["scheme"] == scheme and r[goal.lower()]]
            first = min(candidates, key=lambda r: r["min_k"], default=None)
            yield dict(scheme=scheme, original=original, goal=goal,
                       status="ATTAINED" if first else "IMPOSSIBLE",
                       min_k=first["min_k"] if first else None,
                       ranking=first["ranking"] if first else "",
                       removed=first["removed"] if first else "",
                       sets=sum(r["sets"] for r in candidates))
