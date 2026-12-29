"""Проверка достижимости и диапазона числа несовпадающих знаков"""

import json
from itertools import combinations
from collections import defaultdict
from fractions import Fraction as Q

from attribution import PAIRS, YEARS, check, key
from geometry import sign, signs, symbol
from study import COMPARISONS


def axes(row):
    if row["family"] == "PARTS":
        return [(row["pair"], name) for name in ("selection", "exposure", "projected_diff")]
    if row["family"] == "COST":
        return [(row["pair"], name) for name in ("net", "fee_diff", "projected_diff")]
    return [(pair, row["family"]) for pair in PAIRS]


def replay_means(records, joint_means):
    """На тех же назначениях получаем примеры для логарифмических средних"""
    groups = defaultdict(list)
    for r in records:
        for y in (r["year"], "ALL"):
            groups[y, r["pair"]].append(r)
    for example in joint_means:
        z = {v: Q(x) for v, x in json.loads(example["z"]).items()}
        log_signs = []
        for (p, term), field in zip(axes(example), ("first", "second", "third")):
            batch = groups[example["year"], p]
            total = lo = hi = Q()
            for r in batch:
                value = r["forms"][term].value(z)
                total += value
                a, b = r["enclosure"]
                lo += value*(a if value >= 0 else b)
                hi += value*(b if value >= 0 else a)
            check(total/len(batch) == example[field], "replayed mean")
            log_signs.append(symbol(sign(lo)) if sign(lo) == sign(hi) else "?")
        example["log_signs_at_z"] = "".join(log_signs)


def enrich_counts(counts, records, cases):
    """Минимум и максимум отдельно для одной пары, без сложения пределов трех пар"""
    attainable = defaultdict(set)
    for c in cases:
        name = {"PARTS": "exposure_flip", "COST": "projected_fee_flip"}.get(c["family"])
        if name:
            s = c["signs"]
            attainable[key(c), c["pair"], name].add({s[0], s[2]} == {"+", "-"})
    for r in records:
        for name in ("selection_vs_observed", "archive_fee_flip"):
            left, right = COMPARISONS[name]
            order = sign(r["forms"][right].base)
            attainable[key(r), r["pair"], name] = {s*order < 0 for s in signs(r["forms"][left])}
    for c in counts:
        flags = [choices for (k, p, name), choices in attainable.items()
                 if p == c["pair"] and name == c["comparison"] and c["year"] in (k[0], "ALL")]
        check(len(flags) == c["comparable"] + c["unknown"], "comparison scope")
        c["min_opposite"] = sum(min(a) for a in flags)
        c["max_opposite"] = sum(max(a) for a in flags)


def cuts(points):
    """Точки, внутренности промежутков и правый хвост на неотрицательной полуоси"""
    levels = sorted({Q(), *(x for x in points if x >= 0)})
    for a, b in zip(levels, levels[1:]):
        yield a
        yield (a+b)/2
    yield levels[-1]
    yield levels[-1]+1


def cells(forms):
    """Все знаки для одного периода с не более чем двумя неизвестными"""
    names = sorted(set().union(*(f.slopes.keys() for f in forms)))
    if not names:
        yield {}
        return
    check(len(names) <= 2, "outside two-dimensional scope")
    x = names[0]
    levels = set()
    lines = {(Q(), Q())}
    for f in forms:
        a = f.slopes.get(x, Q())
        b = f.slopes.get(names[1], Q()) if len(names) == 2 else Q()
        if b:
            lines.add((-f.base/b, -a/b))
        elif a:
            levels.add(-f.base/a)
    for (c, a), (d, b) in combinations(sorted(lines), 2):
        if a != b:
            levels.add((d-c)/(a-b))
    for u in cuts(levels):
        if len(names) == 1:
            yield {x: u}
        else:
            for v in cuts(c+a*u for c, a in lines):
                yield {x: u, names[1]: v}


def flip_bounds(records):
    """Количество строгих смен знака одновременно у трех пар, затем сумма по периодам"""
    periods = defaultdict(list)
    for r in records:
        periods[key(r)].append(r["forms"])
    by_period = {}
    for k, triplet in periods.items():
        possibilities = {name: {} for name in COMPARISONS}
        forms = [f[t] for f in triplet for t in ("projected_diff", "net", "selection")]
        for z in cells(forms):
            for name, (left, right) in COMPARISONS.items():
                count = sum(f[left].value(z)*f[right].value(z) < 0 for f in triplet)
                possibilities[name].setdefault(count, z)
        by_period[k] = possibilities
    for y in (*YEARS, "ALL"):
        for name in COMPARISONS:
            sums = {0: {}}
            for k, options in by_period.items():
                if y not in ("ALL", k[0]):
                    continue
                new = {}
                for total, vector in sums.items():
                    for count, z in options[name].items():
                        new.setdefault(total+count, vector | z)
                sums = new
            for total, z in sorted(sums.items()):
                yield dict(year=y, comparison=name, pairs=99 if y == "ALL" else 33,
                           opposite=total, z=json.dumps({v: str(x) for v, x in z.items() if x},
                                                       sort_keys=True))
