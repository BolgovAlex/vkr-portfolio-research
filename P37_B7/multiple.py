"""Independent enumeration on 2 reserve buckets and 7 eligible rows."""
from collections import Counter
from decimal import Decimal
from fractions import Fraction as Q
from io import BytesIO
from itertools import product
from math import fsum, nextafter, ulp
from random import Random

import numpy as np
from audit import audit, BINARY, DECIMAL, KINDS
from generate import contract, digest
from pinned import load


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    api = load()
    cash = Decimal("10")
    names = "ABCDEF"
    ref = (1, 0, 0, 1, 0, 0)
    cov = np.diag([1, 0, 0, 1, 0, 1])
    buys = tuple(api.base.Buy(c, 100, Decimal("1.06" if i > 3 else "1.05"),
                              i//3, 1, ref[i]) for i, c in enumerate(names))
    # Exactly one share per group, reserves differ only by use of E or F.
    groups = {}
    for q in product((0, 1), repeat=6):
        if sum(q[:3]) == sum(q[3:]) == 1:
            groups.setdefault(q[4]+q[5], []).append(q)
    eligible = []
    for group, candidates in sorted(groups.items()):
        ctrl = min(candidates, key=lambda q: (sum(a != b for a, b in zip(q, ref)), q))
        assert ctrl == (ref if not group else (1, 0, 0, 0, 0, 1))
        for q in sorted(candidates):
            if q != ctrl:
                assert q[0]+q[3]+q[5] < 2
                eligible.append((q, ctrl))
    assert len(eligible) == 7

    e = 1e-9
    values = (0., ulp(0.), nextafter(e, 0.), e, nextafter(e, 1.), 2*e,
              0.125, 1., 1.+e, -1., -e, -2*e, 32., -32.)
    counts = Counter()
    rng = Random(727)
    for _ in range(256):
        net = tuple(rng.choice(values) for _ in names)
        model = api.base.Forecast((1.,)*6, net, (0.,)*6)
        file = BytesIO()
        pk, rec = api.j2.evaluate(buys, cash, cov, model, model, journal=file)
        assert rec["complete"] and rec["paired_buckets"] == 2 and rec["variance_eligible"] == 7
        spec = contract(api, buys, cash, cov, {"J": model, "F": model}, pk, rec)
        result = audit(spec, file, digest(spec), api.base.worst_mask)
        assert result["status"] == "VERIFIED"
        role = result["roles"]["J"]
        counts[role["decision"]] += 1
        counts["priority_changes"] += role["mask_priority"]
        counts["ties_changed"] += role["mask_set"]
        for i, eps in enumerate((BINARY, BINARY, DECIMAL)):
            scores, mask_ids = [], []
            for q, m in eligible:
                if i:
                    terms = [Q(v)*(x-y) for v, x, y in zip(net, q, m)]
                    masks = [sum(v for j, v in enumerate(terms) if j != k) for k in range(-1, 6)]
                    d = min(masks)
                    ids = [name for name, a in zip("-"+names, masks) if a == d]
                else:
                    terms = [v*(x-y) for v, x, y in zip(net, q, m)]
                    largest = max([0.] + terms)
                    d = Q(fsum(terms)-largest)
                    ids = [name for name, a in zip("-"+names, [0.]+terms) if a == largest]
                scores.append(d)
                mask_ids.append(ids)
            best = max(scores)
            band = [j for j, d in enumerate(scores) if d > eps and best-d <= eps]
            idx = band[0] if band else None
            expected = eligible[idx][0] if band else ref
            ans = role[KINDS[i]]
            assert tuple(ans["lots"]) == expected and ans["fallback"] == (not band)
            assert ans["ties_in_priority_order"] == (mask_ids[idx] if band else [])
            db = scores[idx] if band else None
            b = max(scores[:idx]+scores[idx+1:]) if band else None
            a = max(scores[:idx], default=None) if band else None
            assert ans["D_G_B_A_e"] == [str(x) if x is not None else None
                                         for x in (db, best, b, a, eps)]
            counts["resolved"] += 1
            counts["multi_in_band"] += len(band) > 1
            counts["fallback"] += not band
    print("seed=727 cases=256", sorted(counts.items()))


if __name__ == "__main__":
    main()
