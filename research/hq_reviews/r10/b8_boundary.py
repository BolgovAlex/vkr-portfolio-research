"""Reconstruct B8-C3 boundaries from published C3-X scores and mask witnesses.
The independent exclusion of the other 472802 packages is a premise from the
Mac review, not a local replay of private orders.
"""
import argparse
import json
from decimal import Decimal
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

J2 = Path("research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution/j2")
PINS = {
    "boundary": "446402dbac08a12185d660c09ae1bf441fd1519cba6802b94f14f7b0f546436a",
    "witness": "9a32bb95c980a49756537ce33b0f47f3f6b7be49f5216355c4dca27f8d0e1286",
    "release-review": "6ba48c932958088d599f9deda52aa46a75840209277c659523aa5d469e2064e5",
    "machine_gate": "b3fdca19974a14f597045a782983e9195e5336a74b42f8614586e73d85b71de0",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def run(c3x, b8):
    raw = {name: ((c3x if name == "machine_gate" else b8) / (name + ".json")).read_bytes() for name in PINS}
    for name, buf in raw.items():
        require(sha256(buf).hexdigest() == PINS[name], name)
    bound, witness, review, source = (json.loads(raw[k]) for k in PINS)
    require(source["rows"] == bound["rows"] == 472804 and bound["excluded"] == 472802, "counts")
    require(bound["scope"] == ["0", "1"] and bound["retained"] == 2, "coverage")
    require(review["rows_sha256"] == bound["rows_sha256"], "parent rows")
    require(review["independent_witness_evidence_sha256"] == PINS["witness"], "witness")
    for mode, label, e in (("decimal", "decimal", Q(1, 10**9)), ("binary64", "dyadic", Q.from_float(1e-9))):
        records = witness[mode]
        require(records["ranks"]["J"] < records["ranks"]["F"], "priority")
        rows = records["checks"]
        roles = {k: v[label] for k, v in source["roles"].items()}
        require(roles["H"]["decision_sha256"] == roles["F"]["decision_sha256"], "H=F")
        f0, g0, j0, _, e0 = map(Q, roles["H"]["D_G_B_A_e"])
        j1, g1, f1, _, e1 = map(Q, roles["J"]["D_G_B_A_e"])
        require(g0 == f0 > j0 > e and g1 == j1 > f1 > e and e == e0 == e1, "endpoints")
        for t, f, j in [("t0", f0, j0), ("t1", f1, j1)]:
            for role, mask, score in (("F", 7, f), ("J", 21, j)):
                require(rows[t]["masks_active"][role] == [mask], "mask")
                require(Q(rows[t]["scores_usd"][role]) == score, "score")
        # A mask minimizing at both endpoints minimizes on the entire segment.
        slope = (f0 - j0) - (f1 - j1)
        edge = (f0 - j0 - e) / slope
        require(0 < edge < (f0 - j0)/slope < 1, "unique edge")
        for rec in (review["checks"][mode], bound["checks"][mode]):
            require(rec["closed"] is True and Q(rec["left"]) == edge, "inclusion")
        for rec in rows.values():
            t = Q(rec["t"])
            diff = (1 - t)*(f0 - j0) + t*(f1 - j1)
            require(diff == Q(rec["D_F_minus_D_J_usd"]), "difference")
            require(("J" if diff <= e else "F") == rec["winner"], "choice")
        require(Q(rows["boundary"]["t"]) == edge and Q("0.682361617831518") < edge, "rounding")
        print(mode, edge, Decimal(edge.numerator)/Decimal(edge.denominator), "included, rounded decimal selects F")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("b8_repo", type=Path, help="Checkout of fe952dbb07c196d08a1892ea1af67de235270db1")
    cli.add_argument("--hq", type=Path, default=Path("."))
    args = cli.parse_args()
    run(args.hq / J2 / "c4/c3_x", args.b8_repo / J2 / "b8_c3/evidence")
