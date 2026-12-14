"""Tiny full J2 orders, exact mask oracle, and negative controls."""
from copy import deepcopy
from decimal import Decimal as D
from fractions import Fraction as Q
from io import BytesIO
from itertools import product
from math import nextafter, fsum, lcm
import json

import numpy as np
from audit import audit, BINARY, DECIMAL, KINDS, score
from generate import contract, digest
from pinned import load


def examine(api, label, k, x, y, flags, *, extra=False, empty=False):
    # A and B together replace C. D is the only name in group 1.
    marks = [100, 100, 100*(1+k), 100] + ([200] if extra else [])
    ref = (0, 0, 1, 1) + ((0,) if extra else ())
    cap = (1, k, 1, 1) + ((1,) if extra else ())
    limit = [D(m)*D("0.0105") for m in marks]
    if extra:
        limit[2] += D("0.01")
    names = "ABCDE"[:len(marks)]
    buys = tuple(api.base.Buy(name, marks[i], limit[i], int(i == 3), cap[i], ref[i])
                 for i, name in enumerate(names))
    cash = D("100")
    net = (x, y, 0., 0.) + ((0.,) if extra else ())
    model = api.base.Forecast(tuple(m/100 for m in marks), net, (0.,)*len(net))
    risk = tuple(int(i in (2, 4) and not empty) for i in range(len(ref)))
    cov = np.diag(risk)
    out = BytesIO()
    packages, receipt = api.j2.evaluate(buys, cash, cov, model, model, journal=out)
    spec = contract(api, buys, cash, cov, {"J": model, "F": model}, packages, receipt)
    assert receipt["complete"] is True
    content = out.getvalue()
    journal = [json.loads(line) for line in content.splitlines()[1:]]

    # Rebuild all observations, including reserves and M, before trusting the seal.
    target = sum(m*q for m, q in zip(marks, ref))
    slack = target//50
    buckets = {}
    for lots in product(*(range(v+1) for v in cap)):
        total = sum(m*q for m, q in zip(marks, lots))
        if not target-slack <= total <= target:
            continue
        if any(abs(sum((q-s)*m for i, (q, s, m) in enumerate(zip(lots, ref, marks))
                       if (i == 3) == group)) > slack for group in (False, True)):
            continue
        reserve = sum(q*Q(v) for q, v in zip(lots, limit))*Q(10003, 10000)
        assert reserve <= cash
        buckets.setdefault((total, reserve), []).append(lots)
    table = {}
    for (total, reserve), members in buckets.items():
        def key(q):
            return sum(abs(a-b)*m for a, b, m in zip(q, ref, marks)), q
        def var(q):
            return sum(v*Q(a*m, total)**2 for v, a, m in zip(risk, q, marks))
        ctrl = min(members, key=key)
        for q in members:
            stage = ("matched_control" if q == ctrl else "variance_pass"
                     if var(ctrl)-var(q) > Q(1, 10**15) else "variance_rejected")
            table[q] = total, reserve, True, ctrl, stage
    assert len(table) == len(journal) == (3 if extra else 2)
    assert table == {tuple(q): (total, Q(amt), funded, tuple(m), stage)
                     for total, amt, q, funded, m, stage in journal}
    seal = digest(spec)
    result = audit(spec, out, seal, api.base.worst_mask)
    assert result["status"] == "VERIFIED", result
    assert result["rows"] == (0 if empty else 1)
    role = result["roles"]["J"]
    assert role == result["roles"]["F"]
    assert [int(role[kind]["fallback"]) for kind in KINDS] == list(map(int, flags))
    if empty:
        assert all(role[kind]["radius"] is None for kind in KINDS)
        print(label, "no eligible rows", flags, "infinite")
        return
    q, = [v for v in table if table[v][-1] == "variance_pass"]
    control = table[q][-2]
    assert (control != ref) == extra
    delta = tuple(a-b for a, b in zip(q, control))
    signed = [d*Q(v) for d, v in zip(delta, net)]
    all_values = [sum(v for j, v in enumerate(signed) if j != i)
                  for i in range(-1, len(net))]
    exact = min(all_values)
    masks = tuple(i-1 for i, v in enumerate(all_values) if v == exact)
    scale = lcm(*(v.denominator for v in signed), *(Q(v).denominator for v in net))
    f, u, fm, xm = score(delta, net, [int(Q(v)*scale) for v in net], api.base.worst_mask)
    assert xm == masks and Q(u, scale) == exact
    assert f == fsum(d*v for d, v in zip(delta, net))-max([0.] + [d*v for d, v in zip(delta, net)])
    for mode, value, eps in zip(KINDS, (Q(f), exact, exact), (BINARY, BINARY, DECIMAL)):
        decision = role[mode]
        assert Q(decision["D_G_B_A_e"][1]) == value
        assert tuple(decision["lots"]) == (q if value > eps else ref)
    if label == "mask_only":
        assert fm == (0, 1) and xm == (1,) and f == exact == 1
        assert role["mask_priority"] == 1 and role["same"] == [True]*3
    print(label, x.hex(), y.hex(), flags, f.hex(), str(exact),
          "ties", fm, xm, "M", control, "contract", seal)
    if label == "false_pass":
        def reject(meta, data, anchor=seal):
            check = audit(meta, BytesIO(data), anchor, api.base.worst_mask)
            assert check["status"] == "UNKNOWN", check
            return check["reason"]
        bad = deepcopy(spec)
        bad["source"]["complete"] = False
        reasons = [reject(bad, content, digest(bad)), reject(spec, content, None),
                   reject(spec, content[:-1]), reject(spec, content+content.splitlines(True)[1]),
                   reject(spec, content.replace(b"variance_pass", b"variance_rejected"))]
        for field in ("models", "S", "threshold", "orders", "machine", "covariance"):
            altered = deepcopy(spec)
            altered[field] = None
            reasons.append(reject(altered, content))
        print("UNKNOWN checks", len(reasons), sorted(set(reasons)))


def early(api):
    model = api.base.Forecast((1.,), (0.,), (0.,))
    for z, money, status in ((1, "0", "empty_feasible_set"), (0, "10", "zero_budget"),
                             (1, "10", "incomplete")):
        buys = (api.base.Buy("A", 100, D("1.05"), 0, 1, z),)
        cash, cov, out = D(money), np.diag((1.,)), BytesIO()
        extra = {"limits": api.j2.SearchLimits(vectors=0)} if status == "incomplete" else {}
        packages, rec = api.j2.evaluate(buys, cash, cov, model, model, journal=out, **extra)
        assert rec["status"] == status and "winners" not in rec
        spec = contract(api, buys, cash, cov, {"J": model, "F": model}, packages, rec)
        answer = audit(spec, out, digest(spec), api.base.worst_mask)
        if status == "incomplete":
            assert spec["machine"] is None and answer["status"] == "UNKNOWN"
        else:
            assert answer["status"] == "VERIFIED" and answer["rows"] == 0
            assert all(role[k]["fallback"] and role[k]["radius"] is None
                       for role in answer["roles"].values() for k in KINDS)
        print("early", status, answer["status"])


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    api = load()
    early(api)
    e = 1e-9
    examine(api, "false_pass", 1, 1., nextafter(e, 0.), "011")
    examine(api, "miss", 1, 32., nextafter(e, 1.), "100")
    examine(api, "two_thresholds", 1, 1., e, "010")
    examine(api, "mask_only", 3, 1., nextafter(1/3, 1.), "000")
    examine(api, "product", 3, nextafter(nextafter(e, 1.), 1.), e/3, "100")
    examine(api, "other_M", 1, 1., nextafter(e, 0.), "011", extra=True)
    examine(api, "empty", 1, 1., e, "111", empty=True)


if __name__ == "__main__":
    main()
