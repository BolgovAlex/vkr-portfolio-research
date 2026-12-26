"""Общий набор раскрытий. Все потери и проверки строгого знака целочисленные"""

from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction as F
from itertools import combinations
from math import comb

from source import check


def adverse(item, name, mode, c):
    low, high = item.edges(name, mode)
    if c < 0 and high is None:
        return None
    return c*(item.value-(low if c >= 0 else high))


class Problem:
    def __init__(self, mode, keys, forms):
        self.mode = mode
        self.keys = keys
        self.forms = forms
        self.prices = tuple(sorted(k for k in keys if k.startswith("P:")))
        self.rights = tuple(sorted(k for k in keys if k.startswith("D:")))
        self.margin = tuple(f.known for f in forms.values())
        self.incompatible = tuple(k for k in self.prices if mode == "BAND20" and
                                  not keys[k].low <= keys[k].value <= keys[k].high)
        self.loss = {k: tuple(adverse(keys[k], k, mode, f.coeff[k]) for f in forms.values())
                     for k in keys}
        self.must = tuple(k for k in self.prices if not self.safe(self.loss[k]))
        self.neutral = tuple(k for k in self.prices if not any(self.loss[k]) and k not in self.must)
        self.variable = tuple(k for k in self.prices if k not in self.must and k not in self.neutral)

    def safe(self, damage):
        return all(x is not None and x < a for x, a in zip(damage, self.margin, strict=True))

    def price_states(self):
        # Раскрываем или оставляем неизвестной каждую из оставшихся значимых цен
        def walk(i, kept, damage):
            if i == len(self.variable):
                yield tuple(sorted(kept)), damage
                return
            k = self.variable[i]
            yield from walk(i+1, kept+(k,), damage)
            changed = tuple(x+y for x, y in zip(damage, self.loss[k], strict=True))
            if self.safe(changed):
                yield from walk(i+1, kept, changed)

        if min(self.margin) > 0:
            yield from walk(0, self.must, (0,)*len(self.forms))

    def right_groups(self):
        # Разные наборы одной длины с одинаковой потерей не отождествляем
        groups = defaultdict(list)
        for d in range(len(self.rights)+1):
            for fixed in combinations(self.rights, d):
                missing = [self.loss[k] for k in self.rights if k not in fixed]
                damage = [0]*len(self.forms)
                for row in missing:
                    for j, value in enumerate(row):
                        if value is None:
                            raise ValueError("STOP: неограниченное право")
                        damage[j] += value
                groups[d, tuple(damage)].append(fixed)
        return groups

    def minimum(self, fixed, claim):
        form = self.forms[claim]
        values = {k: v.value for k, v in self.keys.items()}
        for k, item in self.keys.items():
            c = form.coeff[k]
            if c == 0 or k in fixed:
                continue
            low, high = item.edges(k, self.mode)
            if c < 0 and high is None:
                # Только эта цена отличается от исходной. Свидетель конечен
                delta = (max(form.known, 0)+abs(c)-1)//abs(c)
                return None, {k: item.value+delta}
            values[k] = low if c > 0 else high
        return form.value(values), {k: v for k, v in values.items() if v != self.keys[k].value}


@dataclass
class Frontier:
    status: str
    best: dict
    counts: Counter
    feasible_price_states: int
    right_groups: int


def solve(problem):
    if problem.incompatible:
        return Frontier("INCOMPATIBLE", {}, Counter(), 0, 0)
    if min(problem.margin) <= 0:
        return Frontier("IMPOSSIBLE", {}, Counter(), 0, 0)
    groups = problem.right_groups()
    counts = Counter()
    best = {}
    seen = 0
    for prices, loss in problem.price_states():
        seen += 1
        p = len(prices)
        for (d, extra), rights in groups.items():
            if not problem.safe(tuple(x+y for x, y in zip(loss, extra, strict=True))):
                continue
            # Нейтральные цены могут войти только в более длинные решения
            z = len(problem.neutral)
            for i in range(z+1):
                counts[d, p+i] += len(rights)*comb(z, i)
            if d not in best or p < best[d][0]:
                best[d] = p, []
            if best[d][0] == p:
                best[d][1].extend(r+prices for r in rights)
    for d, (p, items) in best.items():
        check(len(set(items)) == len(items) == counts[d, p], (d, p))
        check(all(counts[d, j] == 0 for j in range(p)), (d, "minimality"))
        items.sort()
    return Frontier("OK", best, counts, seen, len(groups))


def summarize(items):
    items = list(items)
    if not items:
        return dict(count=0, intersection="", first="")
    common = set(items[0])
    for s in items[1:]:
        common.intersection_update(s)
    return dict(count=len(items), intersection=" ".join(sorted(common)), first=" ".join(min(items)))


def cheapest(front, x):
    check(x > 0 and front.best, "positive cost")
    costs = {d: p+d*x for d, (p, _) in front.best.items()}
    y = min(costs.values())
    opt = tuple(sorted(d for d in costs if costs[d] == y))
    return y, opt, [s for d in opt for s in front.best[d][1]]


def breaks(front):
    cuts = set()
    for a, b in combinations(sorted(front.best), 2):
        x = F(front.best[a][0]-front.best[b][0], b-a)
        if x > 0 and a in cheapest(front, x)[1]:
            cuts.add(x)
    return cuts


def regions(fronts):
    cuts = sorted(set().union(*(breaks(f) for f in fronts)))
    lo = F(0)
    for hi in cuts:
        yield "OPEN_INTERVAL", lo, hi, (lo+hi)/2
        yield "POINT", hi, hi, hi
        lo = hi
    yield "OPEN_INTERVAL", lo, None, lo+1
