"""Small exact regression and negative integrity controls."""
from fractions import Fraction as Q
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tempfile
from random import Random

from scale import UNIT, contract, records
from screen import solve_small
from stream import check, digest, encode, run, scale, verify_receipt


def known():
    half = Q(1, 2)
    flat = [(5, 5)]
    q = [(5, 3)]
    fixtures = [
        ([flat, [(8, 4)]], half, True),
        ([q, flat], half, False),
        ([q, flat, [(6, 5)]], 0, False),
        ([[(Q(7, 2), Q(9, 2)), (Q(9, 2), Q(7, 2))], flat], half, False),
        ([[(5, 7), (7, 5)], [(2, 3)]], 0, True),
        ([[(7, 6)], [(10, 7)]], 1, True),
        ([[(4, 0)]], Q(3, 4), True),
        ([], 0, True),
        ([[(5, 9), (9, 5)], [(4, 9), (9, 4)]], 0, True),
        ([q, flat, [(Q(23, 4), Q(19, 4))]], Q(1, 4), False),
        ([q, flat, [(7, 5)]], half, True),
        ([[(1, 1)]], 0, True),
        ([[(1, 2)]], 0, False),
        ([[(4, 4)], [(5, 5)], [(Q(11, 2), Q(11, 2))]], 0, True),
    ]
    for j, (rows, left, closed) in enumerate(fixtures):
        r = solve_small(rows, 0, 1, complete=True)
        assert r["left"] == left and r["closed"] is closed, (j, r)
        if j == 3:
            assert r["contacts"] == 1 and r["keep"] == (0, 1)
        if j == 8:
            assert r["method"] == "B6" and r["lower"] is None
            assert r["upper"] == (Q(3, 5), False)
        if j == 10:
            assert r["method"] == "point"
            assert r["lower"] == (half, False) and r["upper"] == (half, True)
        if j == 13:
            assert r["winner"] == 1
        print(j, r["winner"], r["left"], r["closed"], r["method"],
              r["lower"], r["upper"], "witness", r["witness"])
    assert solve_small([], 0, 1, complete=None) is None
    assert solve_small([[(-1, 1)]], 0, 1, complete=False) is None


def regression(probe):
    rng = Random(37801)
    total = [0, 0, 0]
    methods = {}
    for _ in range(400):
        rows = {i: [(rng.randint(-2, 10), rng.randint(-2, 10))
                    for _ in range(rng.randint(1, 3))] for i in range(rng.randint(2, 6))}
        a = rng.choice((Q(0), Q(1, 2), Q(17, 25)))
        r = solve_small(list(rows.values()), a, 1, complete=True)
        methods[r["method"]] = methods.get(r["method"], 0)+1
        assert (r["left"], r["closed"]) == probe.component(rows, a, Q(1))
        w = probe.choose(rows, Q(1), Q(1))
        assert w == r["winner"] and r["fallback"] == (w is None)
        if r["witness"] is not None:
            assert a <= r["witness"] <= r["left"]
            assert probe.choose(rows, r["witness"], 1) != w
        if w is None:
            continue
        kept = {i: rows[i] for i in r["keep"]}
        ts = probe.probes(rows, a, Q(1))
        for t in ts:
            assert probe.choose(rows, t, 1) == probe.choose(kept, t, 1)
            assert max(probe.gap(l, t) for l in rows.values()) == max(
                probe.gap(l, t) for l in kept.values())
        total[0] += len(ts)
        total[1] += len(rows)
        total[2] += len(rows)-len(kept)
    assert total == [12127, 1492, 697]
    print("400 HQ", total, sorted(methods.items()))


def integrity():
    lines = [encode(row)+b"\n" for row in records(4)]
    raw = b"".join(lines)

    def bind(data):
        c = contract(2, 4)
        c.update(rows_sha256=sha256(data).hexdigest(), bytes=len(data))
        return c

    base = bind(raw)
    def audit(c, data=raw, trusted=None):
        return check(c, BytesIO(data), digest(c) if trusted is None else trusted, BytesIO())

    assert audit(base)["a"] == "0"
    narrow = bind(raw)
    narrow["H"][21] = 14*UNIT
    r = audit(narrow)
    assert (r["a"], r["left"], r["closed"]) == ("17/25", "10/11", False), r
    assert audit({**narrow, "J_rank": 0})["a"] == "0"
    assert audit({**narrow, "F_rank": None})["a"] == "0"
    equality = bind(raw)
    equality["H"][21] = 99*UNIT//8
    assert audit(equality)["guard_usd"] == "0" and audit(equality)["a"] == "0"
    # Same S lots can denote a winner or a fallback. Only the flag distinguishes them.
    same = {**base, "S": records_as_vector(lines[1])}
    assert audit(same)["winner"] == 2 and not audit(same)["fallback"]
    zero = {**same, "J": [0]*27}
    assert audit(zero)["fallback"] and audit(zero)["a"] == "0"
    empty = {**bind(b""), "count": 0, "F_rank": None, "J_rank": None}
    assert audit(empty, b"")["fallback"] and audit(empty, b"")["left"] == "0"
    assert scale([0.1], [1e-9])["unit"] % Q(0.1).denominator == 0

    scratch = BytesIO(b"nonempty")
    assert check(base, BytesIO(raw), digest(base), scratch)["status"] == "UNKNOWN"
    assert scratch.getvalue() == b"nonempty"
    failures = []
    def bad(c, data=raw, trusted=None):
        answer = audit(c, data, trusted)
        assert answer["status"] == "UNKNOWN", answer
        failures.append(answer["reason"])

    bad({**base, "complete": False})
    bad(base, raw, "")
    bad(base, raw[:-1])
    bad(base, b"".join(lines[:-1]))
    bad(base, raw+lines[-1])
    bad(narrow, raw, digest(base))
    bad({**base, "count": 5})
    bad({**base, "e": 1})
    bad({**base, "J_rank": 4})
    unordered = b"".join(reversed(lines))
    bad(bind(unordered), unordered)
    broken = list(records(4))
    broken[0][1][25] -= 1
    data = b"".join(encode(row)+b"\n" for row in broken)
    bad(bind(data), data)
    with tempfile.TemporaryDirectory() as d:
        m, p, k = [Path(d)/x for x in ("manifest", "input", "kept")]
        m.write_bytes(encode(base))
        p.write_bytes(raw)
        anchor = digest(base)
        r = run(m, p, anchor, k)
        assert verify_receipt(m, p, anchor, k, r)
        wrong_type = dict(r, closed=int(r["closed"]))
        assert wrong_type == r and not verify_receipt(m, p, anchor, k, wrong_type)
        reduced = k.read_bytes()
        k.write_bytes(reduced.split(b"\n", 1)[1])
        assert not verify_receipt(m, p, anchor, k, r)
        fake = dict(r, kept_sha256=sha256(k.read_bytes()).hexdigest(),
                    kept_bytes=k.stat().st_size, retained=r["retained"]-1)
        assert not verify_receipt(m, p, anchor, k, fake)
    print("narrow, equality, S flag, fallback, empty, binary scale OK")
    print("UNKNOWN", len(failures), "reduced attacks rejected 2, wrong JSON type rejected 1", sorted(set(failures)))


def records_as_vector(line):
    import json
    return json.loads(line)[0]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    from replay import inputs
    from types import ModuleType
    data = inputs()
    module = ModuleType("probe")
    exec(compile(data["../hq/probe_b8.py"], "probe_b8.py", "exec"), module.__dict__)
    known()
    regression(module)
    integrity()
