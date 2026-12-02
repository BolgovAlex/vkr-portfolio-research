"""Verify exact annual loss decisions under an imbalance of two refusal masks."""

from argparse import ArgumentParser
from fractions import Fraction as Q
import gzip
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
INFORMATION = HERE.parent
BOOKS = INFORMATION.parent
sys.path.extend((str(INFORMATION), str(INFORMATION / "within_sign")))

from risk import dot, feasible_vertices
from study import book_losses, partitions


def frozen_inputs(protocol):
    inputs = {}
    for path, digest in protocol["sha256_relative_to_annual_joint_caps"].items():
        raw = (BOOKS / path).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Input checksum differs: {path}")
        if not path.endswith(".py"):
            inputs[path] = json.loads(gzip.decompress(raw) if path.endswith(".gz") else raw)
    return inputs


def risk_lines(masses, rates, losses, members, limit):
    base = tuple(losses[i]["base"] > limit for i in range(3))
    left = tuple(losses[i][members[0]] > limit for i in range(3))
    right = tuple(losses[i][members[1]] > limit for i in range(3))
    intercept = dot(masses, base)
    total = tuple(m * r for m, r in zip(masses, rates, strict=True))
    intercept += dot(total, tuple(Q(a + b, 2) - c for a, b, c in zip(left, right, base, strict=True)))
    slope = dot(total, tuple(Q(abs(a - b), 2) for a, b in zip(left, right, strict=True)))
    return intercept, slope, left, right


def reference_risk(reference, method, haircut, family, cap, origin, q, delta):
    rows = reference["risk_surfaces"][f"{method}/haircut={haircut}/{family}"][str(cap)]
    row, = (row for row in rows if row["origin"] == origin)
    return min(Q(plane["constant"]) + q * Q(plane["q"]) + delta * Q(plane["delta"])
               for plane in row["planes"])


def examine_cap(rows, cap, alpha):
    base = max(a for a, _, _, _, _, _ in rows)
    unrestricted = max(a + b for a, b, _, _, _, _ in rows)
    blocking = None
    eta_limit = None
    if base <= alpha:
        eta_limit = min(Q(1), min(((alpha - a) / b for a, b, *_ in rows if b), default=Q(1)))
        a, b, origin, rates, left, right = max(rows, key=lambda row: (row[0] + row[1] * eta_limit, row[1]))
        assert a + b * eta_limit <= alpha
        if a + b * eta_limit == alpha:
            preferred = tuple((1 + eta_limit * (l - r)) / 2 for l, r in zip(left, right, strict=True))
            blocking = {
                "calendar_origin": origin,
                "family_rates": rates,
                "conditional_first_mask_shares": preferred,
                "risk_intercept": a,
                "risk_slope": b,
            }
    return {
        "cap_pct": cap,
        "worst_risk_eta_0": base,
        "worst_risk_eta_1": unrestricted,
        "maximum_passing_eta": eta_limit,
        "binding_law": blocking,
    }


def calculate():
    raw_protocol = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(raw_protocol)
    source = frozen_inputs(protocol)
    settings = source["protocol.json"]
    study = source["information_series/protocol.json"]
    reference = source["information_series/within_sign/result.json"]
    markets = source["calibration.json"]
    groups, _ = partitions(markets)
    negative = tuple(groups["first_sign"]["negative"])
    masses = tuple(Q(row["weight"]) for row in sorted(markets["regimes"], key=lambda row: row["id"]))
    books = {settings["origin"]: source["paths.json.gz"], **source["transfer/paths.json.gz"]}
    origins = sorted(books)
    assert origins == study["calendar_origins"] and sum(masses) == 1
    assert protocol["eta_domain"] == ["0", "1"]
    alpha = Q(study["maximum_exceedance_probability"])
    limit = Q(study["loss_event_strictly_greater_than_usd"])
    cap_levels = study["ceiling_percent"]
    deltas = tuple(map(Q, protocol["within_sign_delta"]))
    cases = []
    checked = 0
    for method, haircut in product(study["methods"], study["terminal_equity_haircuts"]):
        losses = {
            (cap, date): book_losses(books[date], f"{study['profile']}/{method}/{cap}", Q(haircut))
            for cap, date in product(cap_levels, origins)
        }
        for family, masses_q in protocol["family_masses_q"].items():
            members = settings["families"][family]
            for q, delta in product(map(Q, masses_q), deltas):
                vertices = sorted(feasible_vertices(masses, negative, q, delta))
                rows = []
                for cap in cap_levels:
                    vertices_by_calendar = []
                    for date in origins:
                        calendar = []
                        for rates in vertices:
                            intercept, slope, left, right = risk_lines(
                                masses, rates, losses[cap, date], members, limit
                            )
                            calendar.append((intercept, slope, date, rates, left, right))
                        expected = reference_risk(reference, method, haircut, family, cap, date, q, delta)
                        assert max(row[0] for row in calendar) == expected
                        checked += 1
                        vertices_by_calendar.extend(calendar)
                    rows.append(examine_cap(vertices_by_calendar, cap, alpha))
                cap_at_zero = max(row["cap_pct"] for row in rows if row["maximum_passing_eta"] is not None)
                cap_at_one = max(row["cap_pct"] for row in rows if row["maximum_passing_eta"] == 1)
                cases.append({
                    "method": method, "haircut": haircut, "family": family, "q": q, "delta": delta,
                    "cap_eta_0_pct": cap_at_zero, "cap_eta_1_pct": cap_at_one, "caps": rows,
                })
    return {
        "protocol_sha256": sha256(raw_protocol).hexdigest(),
        "alpha": alpha,
        "loss_threshold_usd": limit,
        "regime_masses": masses,
        "cases": cases,
        "verification": {
            "risk_slices": len(cases),
            "eta_zero_matches_r28": checked,
            "selected_cap_decreases": sum(case["cap_eta_1_pct"] < case["cap_eta_0_pct"] for case in cases),
        },
    }


def main():
    if not __debug__:
        raise SystemExit("Run without -O to retain arithmetic checks")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = calculate()
    raw = (json.dumps(result, indent=2, default=str) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != raw:
            raise SystemExit("result.json differs")
    else:
        target.write_bytes(raw)
    print(json.dumps(result["verification"], sort_keys=True))


if __name__ == "__main__":
    main()
