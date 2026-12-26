"""Полный перебор совместных порядков, префиксов и достаточных наборов"""

from collections import Counter
from itertools import combinations, product
from math import comb

from source import METHODS, MODELS, PAIRS, check


def masks(n, k):
    for bits in combinations((1 << i for i in range(n)), k):
        yield sum(bits)


def labels(ids, mask):
    return " ".join(s for i, s in enumerate(ids) if mask & (1 << i))


def rank(h, b, m):
    scores = {"B": b, "H": h, "M": m}
    return ">".join("=".join(key for key, x in scores.items() if x == level)
                    for level in sorted(set(scores.values()), reverse=True))


def sign(x):
    return (x > 0) - (x < 0)


RANKS = {(sign(b - h), sign(h - m), sign(b - m)): rank(h, b, m)
         for h, b, m in product(range(3), repeat=3)}
LEAD = {order: order.partition(">")[0] for order in RANKS.values()}


def split_sums(forms, start, stop):
    """Базу включаем только в младший блок"""
    rows = [tuple(f.base if start == 0 else 0 for f in forms)]
    for i in range(start, stop):
        rows += [tuple(x + f.delta[i] for x, f in zip(row, forms, strict=True))
                 for row in rows]
    return rows


class Range:
    def __init__(self):
        self.low = self.high = None
        self.low_mask = self.high_mask = None
        self.counts = [0, 0, 0]
        self.first = [None, None, None]

    def add(self, value, mask):
        if self.low is None or value < self.low:
            self.low, self.low_mask = value, mask
        if self.high is None or value > self.high:
            self.high, self.high_mask = value, mask
        s = 1 + sign(value)
        if not self.counts[s]:
            self.first[s] = mask
        self.counts[s] += 1
        return s - 1

    def row(self, method, k, pair):
        return dict(method=method, k=k, pair=pair, masks=sum(self.counts),
                    min_micro=self.low, min_mask=self.low_mask,
                    max_micro=self.high, max_mask=self.high_mask,
                    negative=self.counts[0], zero=self.counts[1], positive=self.counts[2],
                    first_negative=self.first[0], first_zero=self.first[1],
                    first_positive=self.first[2])


def collect_size(n, k, lower, upper, final, bad, tails, examples, out):
    counts, first = Counter(), {}
    ranges = [Range() for _ in range(6)]
    lock_bh, lock_hm, lock_bm, rest_bh, rest_hm, rest_bm = ranges
    cut = (n + 1) // 2
    for mask in masks(n, k):
        a, b, c, d = lower[mask & ((1 << cut) - 1)]
        x, y, z, w = upper[mask >> cut]
        bh, hm, rb, rh = a + x, b + y, c + z, d + w
        locked = RANKS[lock_bh.add(bh, mask), lock_hm.add(hm, mask), lock_bm.add(bh + hm, mask)]
        rest = RANKS[rest_bh.add(rb, mask), rest_hm.add(rh, mask), rest_bm.add(rb + rh, mask)]
        key = locked, rest
        counts[key] += 1
        first.setdefault(key, mask)
        bad[mask] = ((LEAD[locked] != LEAD[final[0]]) | ((locked != final[0]) << 1)
                     | ((LEAD[rest] != LEAD[final[1]]) << 2) | ((rest != final[1]) << 3))
        # Число младших единиц плюс один, включая пустой префикс
        for t in range((mask ^ (mask + 1)).bit_length()):
            tails[t][key] += 1
            examples[t].setdefault(key, mask)

    total = comb(n, k)
    check(counts.total() == total, k)
    for (method, pair), interval in zip(product(METHODS, PAIRS), ranges, strict=True):
        out["bounds"].append(interval.row(method, k, pair))
    for j, method in enumerate(METHODS):
        for order in sorted(LEAD):
            matches = [key for key in counts if key[j] == order]
            out["orders"].append(dict(method=method, k=k, order=order, leader=LEAD[order],
                                      count=sum(counts[key] for key in matches),
                                      first_mask=first[matches[0]] if matches else None))
    for (left, right), count in counts.items():
        out["transitions"].append(dict(k=k, locked_order=left, restated_order=right,
                                       count=count, first_mask=first[left, right]))
    leaders = [(l, r) for l, r in counts if LEAD[l] != LEAD[r]]
    orders = [(l, r) for l, r in counts if l != r]
    out["changes"].append(dict(k=k, masks=total,
        leader_changes=sum(counts[p] for p in leaders),
        first_leader_mask=first[leaders[0]] if leaders else None,
        order_changes=sum(counts[p] for p in orders),
        first_order_mask=first[orders[0]] if orders else None))


def prefixes(forms, final, tails, examples, out):
    n = len(tails) - 1
    for t, counts in enumerate(tails):
        mask = (1 << t) - 1
        check(counts.total() == 1 << (n - t), t)
        for j, method in enumerate(METHODS):
            h, b, m = (forms[method, key].value(mask) for key in MODELS)
            current = rank(h, b, m)
            orders, first = Counter(), {}
            for key, count in counts.items():
                orders[key[j]] += count
                first.setdefault(key[j], examples[t][key])
            row: dict = dict(method=method, tick=t, mask=mask, H_micro=h, B_micro=b, M_micro=m,
                             BH_micro=b - h, HM_micro=h - m, BM_micro=b - m,
                             order=current, final_order=final[j], completions=counts.total())
            for goal, target in (("leader", LEAD), ("order", {s: s for s in LEAD})):
                different = [s for s in orders if target[s] != target[final[j]]]
                row[goal + "_guaranteed"] = "NO" if different else "YES"
                row[goal + "_counterexamples"] = sum(orders[s] for s in different)
                row[goal + "_first_counterexample"] = first[different[0]] if different else None
            out["prefix"].append(row)
            for s, count in orders.items():
                out["completions"].append(dict(method=method, tick=t, order=s, count=count,
                                               first_mask=first[s]))


def spread_failures(bad, n):
    """В F по каждому биту цели получаем ИЛИ контрпримеров во всех надмножествах F"""
    for j in range(n):
        step = 1 << j
        for start in range(0, 1 << n, step * 2):
            for i in range(start, start + step):
                bad[i] |= bad[i + step]


def guarantees(ids, final, bad, out):
    n = len(ids)
    spread_failures(bad, n)
    targets = list(product(METHODS, ("leader", "order")))
    found = set()
    for k in range(n + 1):
        first: list[int | None] = [None] * 4
        count = [0] * 4
        common = [(1 << n) - 1] * 4
        for mask in masks(n, k):
            for i in range(4):
                if not bad[mask] & (1 << i):
                    if count[i] == 0:
                        first[i] = mask
                    count[i] += 1
                    common[i] &= mask
        for i, (method, goal) in enumerate(targets):
            out["guarantee_counts"].append(dict(method=method, goal=goal, k=k,
                candidates=comb(n, k), sufficient=count[i], first_mask=first[i]))
            if not count[i] or i in found:
                continue
            found.add(i)
            tick = next(t for t in range(n + 1) if not bad[(1 << t) - 1] & (1 << i))
            end = final[i // 2]
            out["guarantees"].append(dict(method=method, goal=goal,
                result=LEAD[end] if goal == "leader" else end,
                prefix_tick=tick, min_fixed=k, optimal_sets=count[i], first_mask=first[i],
                first_ids=labels(ids, first[i]), mandatory_mask=common[i],
                mandatory_ids=labels(ids, common[i])))
    check(len(found) == 4, "guarantees")


def analyze(ids, forms):
    n = len(ids)
    final = [rank(*(forms[m, key].value((1 << n) - 1) for key in MODELS)) for m in METHODS]
    # Третья разность равна сумме первых двух на той же маске
    gaps = [forms[m, pair] for m in METHODS for pair in PAIRS[:2]]
    cut = (n + 1) // 2
    lower = split_sums(gaps, 0, cut)
    upper = split_sums(gaps, cut, n)
    tails = [Counter() for _ in range(n + 1)]
    examples = [{} for _ in range(n + 1)]
    bad = bytearray(1 << n)
    out = {name: [] for name in ("bounds", "orders", "changes", "transitions",
                                 "prefix", "completions", "guarantees", "guarantee_counts")}
    for k in range(n + 1):
        collect_size(n, k, lower, upper, final, bad, tails, examples, out)
    prefixes(forms, final, tails, examples, out)
    guarantees(ids, final, bad, out)
    return out
