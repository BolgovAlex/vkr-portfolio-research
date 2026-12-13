"""Deterministic exact fixtures, in e unless the B3 source specifies USD."""
from fractions import Fraction as Q
from pathlib import Path
import sys

from component import direct, masks, path, solve, value

ROOT = Path(__file__).resolve().parents[1]
HALF = Q(1, 2)


def flat(b, a=0):
    return ((b, a), (b, a))


def check(label, rows, expected, left, closed, *, isolated=False, mask="fixed",
          fallback="S", other=None):
    ans = solve(rows, complete=True, fallback=fallback)
    win = (expected, False) if expected is not None else (fallback, True)
    assert ans.winner == win == direct(rows, 1, fallback)[0], (label, ans)
    assert type(ans.left) is Q and (ans.left, ans.closed) == (left, closed), (label, ans)
    assert (ans.isolated, ans.mask) == (isolated, mask), (label, ans)
    assert (direct(rows, left, fallback)[0] == win) == closed
    if left == 0 and closed:
        assert ans.witness is ans.other is None
    else:
        t = ans.witness
        assert type(t) is Q and 0 <= t <= left and (t < left) == closed
        assert win != ans.other == direct(rows, t, fallback)[0]
        if other is not None:
            assert ans.other == other
    interval = "{1}" if left == 1 else ("[" if closed else "(")+str(left)+",1]"
    print(label, win, interval, ans.reason, "isolated", ans.isolated,
          "mask", ans.mask, "witness", ans.witness, ans.other)
    return ans


def fixtures():
    tent = ((2, 1), (3, -1))
    pair = [("q", tent), ("w", flat(Q(5, 2)))]
    check("point_challenger", pair + [("k", flat(Q(7, 2)))], "w", HALF, False,
          isolated=True, other=("q", False))
    check("no_background", pair, "q", 0, True, mask="switch")
    check("closed_left", [("w", flat(2)), ("k", flat(Q(7, 2), -1))], "w", HALF,
          True, other=("k", False))
    check("return_at_one", [("q", flat(2, -1))], None, 1, True, mask="n/a")
    check("empty_complete", [], None, 0, True, mask="n/a")
    check("mask_only", [("w", tent)], "w", 0, True, mask="switch")
    for flag in (None, False):
        assert solve([], complete=flag) is None and solve(pair, complete=flag) is None
    try:
        solve([("float", flat(1.0))], complete=True)
        raise AssertionError("float accepted")
    except TypeError:
        pass
    print("unknown=4 float-rejected=1")

    check("same_identifier", [("S", flat(2, -1))], None, 1, True, mask="n/a",
          other=("S", False))
    check("empty_terms", [("q", ())], None, 0, True, mask="n/a")
    check("open_at_zero", [("q", flat(2)), ("w", flat(3, 1))], "w", 0, False,
          isolated=True, other=("q", False))
    check("winner_only_at_one", [("q", flat(2, -1)), ("p", flat(3, -2)),
          ("w", flat(2))], "w", 1, True, other=("q", False))
    check("threshold_point", [("q", flat(HALF, 1)), ("w", flat(Q(3, 2), -1))],
          "q", HALF, False, other=("S", True))
    # Here the same packet wins on both sides of the isolated failure of the anchor.
    check("tangent_priority", [("q", flat(Q(3, 2))), ("w", flat(2)),
          ("a", flat(2, 1)), ("b", flat(3, -1))], "w", HALF, False, isolated=True)
    check("endpoint_switch", [("w", ((2, 0), (3, -1)))], "w", 0, True,
          mask="endpoint-switch")
    check("endpoint_tie", [("w", ((3, -1), (2, 0)))], "w", 0, True,
          mask="endpoint-tie")
    check("negative_terms", [("w", ((-2, 1), (-1, 0)))], None, 0, True, mask="n/a")
    delta = Q(1, 2**80)
    narrow = check("narrow", [("q", ((HALF+delta, 1), (Q(3, 2), -1))),
                              ("w", flat(2))], "w", HALF, True, other=("q", False))
    assert HALF-delta < narrow.witness < HALF
    # A signed term can be negative, and the control differs by package.
    per_name = path((Q(2, 10**9), Q(-2, 10**9), 0), (Q(2, 10**9), Q(-2, 10**9), 0),
                    [("u", (1, 0, 0), (0, 1, 0)), ("v", (1, 0, 0), (0, 0, 1))])
    assert per_name[0][1] == ((2, 0), (2, 0), (0, 0))
    check("own_controls", per_name, "u", 0, True)


def worlds():
    sys.path.insert(0, str(ROOT / "P37_B3"))
    import exact
    exact.check_inputs()
    for sign in "+-":
        old, keys, ends, _ = exact.world(sign)
        h, j = zip(*(ends[i] for i in exact.IDS))
        ref = tuple(int(i in exact.REF) for i in exact.IDS)
        packages = [(q, keys[q][2], ref) for q in sorted(keys, key=keys.get)]
        rows = path(h, j, packages)
        assert [x[0] for x in rows] == ["CDB", "CDA"]
        for q, terms in rows:
            assert masks(terms) == [(line.a/exact.EPS, line.b/exact.EPS)
                                    for line in old[q].values()]
        if sign == "+":
            u = Q(535600001, 2070000000)
            result = check("B3+", rows, "CDA", u, False, fallback=exact.REF,
                           other=(exact.REF, True))
            assert result.witness == u and min(value(f, u) for f in masks(rows[1][1])) == 1
        else:
            check("B3-", rows, "CDB", 0, True, mask="switch", fallback=exact.REF)
            z = Q(6539, 10375)
            marks = [value(f, z)*exact.EPS for f in masks(rows[0][1])]
            assert min(marks) == Q(1285011, 518750)
            assert [i for i, d in zip("-"+exact.IDS, marks) if d == min(marks)] == ["Z", "B"]
            print("B3- mask change", z, "Z/B", min(marks), "USD")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    fixtures()
    worlds()
