"""Independent witness and synthetic stream checks for B8.

Each artificial list is complete by construction for this interface test.
M is fixed synthetically inside each cash bucket. This does not certify upstream
enumeration, optimal M, or variance filtering for any real decision.
"""
from collections import Counter
from hashlib import sha256
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
from random import Random

from reviewer import oracle, pick, suite
from screen import solve_small
from stream import check


def witnesses():
    methods = Counter()
    for kind, rows, a, e, _ in suite():
        result = solve_small(rows, a, e, complete=True)
        methods[result["method"]] += 1
        assert result["fallback"] is (result["winner"] is None)
        t = result["witness"]
        if t is None:
            assert result["closed"] and result["left"] == a
        else:
            assert a <= t <= result["left"] <= 1
            assert (t == result["left"]) != result["closed"]
            scores = [min(x+(y-x)*t for x, y in row) for row in rows]
            end = (result["winner"] or 0, result["fallback"])
            assert pick(range(len(rows)), scores, e)[0] != end, kind
    assert methods == dict(bounds=3084, affine=890, fallback=661, B6=88, point=1)
    print("witness and fallback checks", sum(methods.values()), sorted(methods.items()))


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def flows():
    seed = 882001
    rng = Random(seed)
    universe = [tuple(int(i in a) for i in range(5)) for a in combinations(range(5), 2)]
    methods = Counter()
    source = sha256(Path(__file__).read_bytes()).hexdigest()
    for trial in range(72):
        rows, pairs = [], []
        h, j = [[rng.randrange(-6, 9) for _ in range(5)] for _ in range(2)]
        # Equal nominal and reserve. The full priority key reduces to q.
        for q in sorted(rng.sample(universe, rng.randrange(1, 6))):
            m = rng.choice([x for x in universe if x != q])
            pairs.append((q, m))
            # Directly omit the same name from both books. -1 omits nothing.
            masks = []
            for k in range(-1, 5):
                masks.append(tuple(sum((q[i]-m[i])*v[i] for i in range(5) if i != k)
                                   for v in (h, j)))
            rows.append(masks)
        raw = b"".join(encode(pair)+b"\n" for pair in reversed(pairs))
        ref = oracle(rows, 0, 1, Counter())
        c = dict(format="P37-B8-v1", complete=True, order="worst-first",
                 stage="variance_pass", count=len(rows), unit=10**9, e=1, threshold="decimal",
                 ids=list("abcde"), marks=[100]*5, reserve_unit=10**8, reserves=[105031500]*5,
                 caps=[1]*5, S=pairs[0][0], H=h, J=j, J_rank=ref["winner"], F_rank=None,
                 source_sha256=source, rows_sha256=sha256(raw).hexdigest(), bytes=len(raw))
        scratch = BytesIO()
        ans = check(c, BytesIO(raw), sha256(encode(c)).hexdigest(), scratch)
        assert ans["status"] == "VERIFIED", (trial, ans)
        assert ref["winner"] == ans["winner"] and ans["fallback"] is (ref["winner"] is None)
        assert str(ref["left"]) == ans["left"] and ref["closed"] is ans["closed"]
        for side in ("lower", "upper"):
            b = ref[side]
            assert ans[side] == ([str(b[0]), b[1]] if b else None)
        expected = b"".join(str(i).encode("ascii")+b"\t"+encode(pairs[i])+b"\n"
                            for i in reversed(ref["keep"]))
        assert scratch.getvalue() == expected
        assert sha256(expected).hexdigest() == ans["kept_sha256"]
        assert len(expected) == ans["kept_bytes"] and len(ref["keep"]) == ans["retained"]
        methods[ans["method"]] += 1
    assert methods == dict(fallback=48, B6=15, bounds=9)
    print("seed", seed, "complete synthetic streams", sum(methods.values()), sorted(methods.items()))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    witnesses()
    flows()

