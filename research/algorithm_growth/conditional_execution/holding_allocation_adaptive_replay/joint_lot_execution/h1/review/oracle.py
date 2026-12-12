"""Independent H1 arithmetic. No keeper and no imports from selection/planning."""

from collections import defaultdict
from decimal import Decimal as D
from fractions import Fraction as Q
from itertools import product
from math import fsum

import numpy as np

FEE = D("0.0003")
MIN = 1e-9
SCALES = ("F", "H", "J")


def atoms(history, law, marks, limits):
    rows = len(law)
    levels = np.log(history)
    returns = levels[1:] - levels[:-1]
    result = []
    for i, (mark, limit) in enumerate(zip(marks, limits, strict=True)):
        first, selected = [], []
        threshold = float(limit / mark)
        for t in range(rows):
            increment = returns[t, i]
            box = np.array([returns[k, i] for k in range(t, t + 21)])
            change = np.exp(increment + (np.log1p(law[t, i]) - box.sum()) / 21)
            first.append(change)
            if abs(change - threshold) > 1e-12:
                selected.append(change <= threshold)
            else:
                start, following, block = map(
                    Q, map(float, history[[t, t + 1, t + 21], i])
                )
                factor = (following / start) ** 21 * (1 + Q(float(law[t, i]))) * start / block
                selected.append(factor <= (Q(limit) / Q(mark)) ** 21)
        x_mean_factor = fsum(first) / rows
        expected = [[], []]
        for t, (x, fill) in enumerate(zip(first, selected, strict=True)):
            net = (1 + law[t, i]) * x_mean_factor - x * float(1 + FEE)
            expected[0].append(net)
            expected[1].append(net if fill else 0)
        a = x_mean_factor * float(mark)
        b = fsum(x for x, fill in zip(first, selected, strict=True) if fill) / rows * float(mark)
        F, J = (fsum(bundle) / rows * float(mark) for bundle in expected)
        H = b * F / a
        result.append(dict(p=sum(selected)/rows, a=a, b=b, F=F, H=H, J=J,
                           J_minus_H=J-H, J_per_executed_dollar=J/b if b else None))
    return result


def filtered_vectors(cents, reserve_units, groups, cap, standard, cash):
    # Independently branch by each half-roster's marked budget. Then join on total.
    ends = [sum(k * c for k, c, g in zip(standard, cents, groups) if g == group) for group in (0, 1)]
    target = sum(ends)
    budget = target * 2 // 100
    rows = defaultdict(list)

    def half(indices, lower, upper):
        reachable = {0}
        suffix = [reachable]
        for idx in reversed(indices):
            reachable = {r + n*cents[idx] for r in reachable
                         for n in range(min(cap[idx], (upper-r)//cents[idx])+1)}
            suffix.append(reachable)
        suffix.reverse()
        ordered = tuple(tuple(sorted(values)) for values in suffix)
        from bisect import bisect_left
        chosen = []
        def visit(j, amount, reserve):
            future = ordered[j]
            pos = bisect_left(future, max(lower-amount, 0))
            if pos == len(future) or future[pos] + amount > upper:
                return
            if j == len(indices):
                yield amount, reserve, tuple(chosen)
                return
            i = indices[j]
            for qty in range(min(cap[i], (upper-amount)//cents[i])+1):
                chosen.append(qty)
                yield from visit(j+1, amount+qty*cents[i], reserve+qty*reserve_units[i])
                chosen.pop()
        return visit(0, 0, D(0))

    half_ids = [[i for i, g in enumerate(groups) if g == j] for j in (0,1)]
    left, right = [
        half(ids, max(0, t-budget), t+budget) for ids, t in zip(half_ids, ends, strict=True)
    ]
    right_by_mark = defaultdict(list)
    for mark, cash_right, right_lots in right:
        right_by_mark[mark].append((cash_right, right_lots))
    from bisect import bisect_left, bisect_right
    marks_right = sorted(right_by_mark)
    enumerated = rejected = 0
    for lm, lres, lq in left:
        for rm in marks_right[bisect_left(marks_right, target-budget-lm):bisect_right(marks_right,target-lm)]:
            for rres, rq in right_by_mark[rm]:
                enumerated += 1
                reserve = lres+rres
                if reserve > cash:
                    rejected += 1
                    continue
                q = [0]*len(cents)
                for ids, half_q in zip(half_ids,(lq,rq),strict=True):
                    for i, lots in zip(ids,half_q,strict=True):
                        q[i] = lots
                rows[lm+rm,reserve].append(tuple(q))
    return rows, enumerated, rejected


def rows_for_mask(q, m, per_name, scale):
    terms = tuple((v-u)*atom[scale] for v,u,atom in zip(q,m,per_name,strict=True))
    all_masks = tuple((None if n==0 else n-1, fsum(t for i,t in enumerate(terms) if i+1 != n))
                      for n in range(len(terms)+1))
    # Compare exact signed contributions for tie convention independently of sum rounding.
    value, idx = max(((0., -1), *((t,-i-2) for i,t in enumerate(terms))))
    chosen = None if value <= 0 else -idx-2
    mask_scores = dict(all_masks)
    score = mask_scores[chosen]
    if abs(score - min(mask_scores.values())) > 1e-12:
        raise ArithmeticError("Маска не минимизирует балл")
    return score, chosen, mask_scores, terms


def full_oracle(cents, limits, groups, caps, standard, cash, covariance, per_name):
    rows, enumerated, rejected = filtered_vectors(cents, [x*(1+FEE) for x in limits],
                                                  groups, caps, standard, cash)
    scores = defaultdict(dict)
    controls = {}
    variance_count = 0
    def var(q, mark):
        w = np.asarray([x * p / mark for x,p in zip(q,cents,strict=True)])
        return float(w @ covariance @ w)
    for (mark, reserve), choices in rows.items():
        m = min(choices, key=lambda x:(sum(abs(v-s)*p for v,s,p in
                                          zip(x,standard,cents,strict=True)),x))
        controls[mark,reserve] = m
        sigma_m = var(m,mark)
        for q in choices:
            if q != m and var(q,mark) < sigma_m - 1e-15:
                variance_count += 1
                for rule in SCALES:
                    score = rows_for_mask(q,m,per_name,rule)[0]
                    if score > MIN:
                        scores[rule][q] = (score, mark, reserve, m)
    winners = {}
    for rule in SCALES:
        eligible = scores[rule]
        if not eligible:
            mark = sum(q*p for q,p in zip(standard,cents,strict=True))
            reserve = sum(q*limit*(1+FEE) for q,limit in zip(standard,limits,strict=True))
            winners[rule] = (standard, standard, 0., mark, reserve)
            continue
        top = max(x[0] for x in eligible.values())
        q, (score, mark, reserve, m) = min(
            ((q, x) for q,x in eligible.items() if top-x[0] <= MIN),
            key=lambda row: (-row[1][1],row[1][2],row[0]),
        )
        winners[rule] = (q,m,score,mark,reserve)
    return rows, controls, winners, (enumerated, rejected, variance_count)


def test():
    groups = [0,0,1,1,1]
    prices = [10000]*5
    limits = [D(105)]*5
    std = (1,1,1,0,0)
    roster = "CDZAB"
    c = np.array([[0,0,0,0,0], [0,0,.18,-.06,.1]])
    for indices,wanted in (((0,1),(4,4,3)), ((1,0),(4,4,4))):
        starts = [(104,106)[v] for v in indices]
        paths = [[(100.,100.03)]*4 for _ in range(2)]
        for p21 in ((80,98),(102,96),(96,106)):
            paths.append([(starts[i],p21[i]*starts[j]/100) for i,j in product(range(2),repeat=2)])
        per = []
        for xys in paths:
            net = [y-x*float(1+FEE) for x,y in xys]
            a = fsum(x for x,_ in xys)/4
            b = fsum(x for x,_ in xys if x<=105)/4
            F = fsum(net)/4
            J = fsum(n for n,(x,y) in zip(net,xys,strict=True) if x<=105)/4
            per.append(dict(a=a,b=b,F=F,H=b*F/a,J=J))
        rows, ctrs, w, counts = full_oracle(prices, limits, groups, [1]*5, std,
                                           D(100000),np.cov(c,rowvar=False,ddof=1),per)
        assert counts == (3,0,2),counts
        check = tuple(x for rule in SCALES for x in range(3,5) if w[rule][0][x])
        assert check == wanted,(w,check)
        for rule in SCALES:
            q,m,score,*_ = w[rule]
            assert m == std and score > MIN
            assert sum(q) == 3
        print({rule: ("".join(i for i,qty in zip(roster,row[0]) if qty),row[2])
               for rule,row in w.items()})
    history = np.ones((22,3))
    law = np.zeros((1,3))
    mark = [D(100)]*3
    tests = atoms(history,law,mark,[D(99),D(100),D(101)])
    assert tests[0]["p"]==0 and tests[0]["J_per_executed_dollar"] is None
    assert tests[1]["p"]==tests[2]["p"]==1 and tests[1]["F"]==tests[1]["J"]
    print("B2 worlds + boundaries: OK")


if __name__ == "__main__":
    test()
