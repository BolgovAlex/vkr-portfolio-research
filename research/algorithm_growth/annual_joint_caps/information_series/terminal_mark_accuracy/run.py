"""Sensitivity of frozen M05 caps to terminal nominal mark errors."""

from argparse import ArgumentParser
from fractions import Fraction as Q
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
INFORMATION = HERE.parent
BOOKS = INFORMATION.parent
sys.path.extend((str(INFORMATION), str(INFORMATION / "within_sign")))
from risk import dot, feasible_vertices, risk_planes
from study import book_losses, partitions

LIMIT = Q(10000)
ALPHA = Q(1, 100)

def checked_inputs(protocol):
    raw = {}
    for path, digest in protocol["sha256_relative_to_annual_joint_caps"].items():
        data = (BOOKS / path).read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"Frozen input hash mismatch: {path}")
        raw[path] = data
    return raw

def get_accounts(reports, key, members):
    zero = book_losses(reports, key, Q(0))
    full = book_losses(reports, key, Q(1))
    if sorted(zero) != [0, 1, 2] or sorted(full) != [0, 1, 2]:
        raise ValueError(f"Unexpected regimes in {key}")
    result = {}
    for regime in range(3):
        for branch in ("base", *members):
            if branch not in zero[regime] or branch not in full[regime]:
                raise ValueError(f"Missing book {key}, regime {regime}, branch {branch}")
            loss = zero[regime][branch]
            residual = full[regime][branch] - loss
            if residual < 0:
                raise ValueError("Negative terminal residual")
            result[regime, branch] = (loss, residual)
    return result

def upper_risks(accounts, effective_haircut, members, masses, negative, q, delta, vertices):
    risks = {}
    for key, leaves in accounts.items():
        exceed = {leaf: int(loss + effective_haircut * residual > LIMIT)
                  for leaf, (loss, residual) in leaves.items()}
        baseline = tuple(exceed[i, "base"] for i in range(3))
        affected = tuple(Q(sum(exceed[i, branch] for branch in members), len(members)) for i in range(3))
        exact = min(plane.at(q, delta) for plane in risk_planes(masses, baseline, affected, negative))
        changes = tuple(m * (f - b) for m, f, b in zip(masses, affected, baseline, strict=True))
        vertex = max(dot(masses, baseline) + dot(changes, law) for law in vertices)
        if exact != vertex:
            raise ValueError(f"Risk plane and vertex oracle differ at {key}, h_eff={effective_haircut}")
        risks[key] = exact
    return risks

def admission(risks, origins, caps):
    worst = {cap: max(risks[origin, cap] for origin in origins) for cap in caps}
    passing = [cap for cap in caps if worst[cap] <= ALPHA]
    return {"worst_upper_risk_by_cap": worst, "passing_caps_pct": passing, "selected_pct": max(passing, default=None)}

def reference_risks(reference, method, haircut, family, q, delta):
    surfaces = reference["risk_surfaces"][f"{method}/haircut={haircut}/{family}"]
    return {(row["origin"], int(cap)): min(
        Q(plane["constant"]) + q * Q(plane["q"]) + delta * Q(plane["delta"])
        for plane in row["planes"]
    ) for cap, rows in surfaces.items() for row in rows}

def compute():
    protocol_bytes = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_bytes)
    raw = checked_inputs(protocol)
    annual = json.loads(raw["protocol.json"])
    study = json.loads(raw["information_series/protocol.json"])
    reference = json.loads(raw["information_series/within_sign/result.json"])
    branch_reference = json.loads(raw["information_series/branch_mass_imbalance/result.json"])
    calibration = json.loads(raw["calibration.json"])
    by_sign, _ = partitions(calibration)
    negative = tuple(by_sign["first_sign"]["negative"])
    masses = tuple(Q(row["weight"]) for row in sorted(calibration["regimes"], key=lambda row: row["id"]))
    reports = {annual["origin"]: json.loads(gzip.decompress(raw["paths.json.gz"])),
               **json.loads(gzip.decompress(raw["transfer/paths.json.gz"]))}
    origins = tuple(protocol["calendar_origins"])
    caps = tuple(protocol["ceiling_percent"])
    if tuple(sorted(reports)) != origins or sum(masses) != 1 or len(negative) != 2:
        raise ValueError("Frozen calendars or regime law differ")
    epsilons = tuple(Q(x) for x in protocol["terminal_mark_error_fraction"])
    haircuts = tuple(Q(x) for x in protocol["haircut"])
    outputs = []
    boundary_checks = []
    risk_checks = vertex_checks = reference_checks = branch_reference_checks = 0
    for control in protocol["controls"]:
        family = control["family"]
        q, delta = Q(control["q"]), Q(control["delta"])
        members = tuple(annual["families"][family])
        vertices = feasible_vertices(masses, negative, q, delta)
        for method in protocol["policies"]:
            accounts = {(origin, cap): get_accounts(
                reports[origin], f"{study['profile']}/{method}/{cap}", members
            ) for origin in origins for cap in caps}
            # Breakpoints are exact book-level crossings under the adverse price direction.
            for h in haircuts:
                knots = {Q(0), Q(1, 100)}
                for (origin, cap), leaves in accounts.items():
                    for (regime, branch), (loss, residual) in leaves.items():
                        slope = (1 - h) * residual
                        if slope:
                            event = (LIMIT - loss - h * residual) / slope
                            if 0 <= event <= Q(1, 100):
                                knots.add(event)
                ordered = sorted(knots)
                initial_risks = upper_risks(accounts, h, members, masses, negative, q, delta, vertices)
                previous = admission(initial_risks, origins, caps)
                for left, right in zip(ordered, ordered[1:]):
                    probe = (left + right) / 2
                    effective = h + (1 - h) * probe
                    risks = upper_risks(accounts, effective, members, masses, negative, q, delta, vertices)
                    decision = admission(risks, origins, caps)
                    if decision["selected_pct"] != previous["selected_pct"]:
                        boundary_checks.append({
                            "method": method, "family": family, "q": q, "delta": delta,
                            "haircut": h, "first_error_threshold_fraction": left,
                            "error_threshold_bps": left * 10000,
                            "selected_before": previous["selected_pct"],
                            "selected_after": decision["selected_pct"],
                            "loss_at_boundary_does_not_exceed": True,
                            "right_probe_fraction": probe
                        })
                        break
                    previous = decision

            for h in haircuts:
                for epsilon in epsilons:
                    scenarios = [("baseline", Q(0), h),
                                 ("adverse_lower_terminal_mark", Q(1), h + (1 - h) * epsilon),
                                 ("favorable_higher_terminal_mark", Q(-1), h - (1 - h) * epsilon)]
                    for label, direction, effective in scenarios:
                        risks = upper_risks(accounts, effective, members, masses, negative, q, delta, vertices)
                        decision = admission(risks, origins, caps)
                        risk_checks += len(risks)
                        vertex_checks += len(risks)
                        record = {
                            "method": method, "family": family, "q": q, "delta": delta,
                            "eta_equal_masks": Q(protocol["equal_mask_parameter_eta"]),
                            "haircut": h, "epsilon": epsilon, "error_bps": epsilon * 10000,
                            "scenario": label, "loss_error_direction": direction,
                            "effective_haircut": effective, **decision,
                            "calendar_cap_upper_risk": [
                                {"origin": origin, "cap_pct": cap, "risk": risks[origin, cap]}
                                for origin in origins for cap in caps
                            ]
                        }
                        outputs.append(record)
                        if epsilon == 0:
                            expected = reference_risks(reference, method, h, family, q, delta)
                            if risks != expected:
                                raise ValueError(f"Baseline differs from R28 within_sign at {method}/{family}, q={q}, delta={delta}, h={h}")
                            reference_checks += len(risks)
                            if label == "baseline":
                                matches = [row for row in branch_reference["cases"]
                                           if row["method"] == method and row["family"] == family
                                           and Q(row["q"]) == q and Q(row["delta"]) == delta
                                           and Q(row["haircut"]) == h]
                                if len(matches) != 1:
                                    raise ValueError(f"Expected one branch_mass_imbalance eta=0 reference for {method}/{family}, q={q}, delta={delta}, h={h}")
                                expected_aggregate = {int(row["cap_pct"]): Q(row["worst_risk_eta_0"])
                                                      for row in matches[0]["caps"]}
                                actual_aggregate = {cap: max(risks[origin, cap] for origin in origins)
                                                    for cap in caps}
                                if actual_aggregate != expected_aggregate:
                                    raise ValueError(f"Baseline aggregate differs from branch_mass_imbalance eta=0 for {method}/{family}, q={q}, delta={delta}, h={h}")
                                branch_reference_checks += len(caps)
    frozen_code_hashes = {name: sha256((HERE / name).read_bytes()).hexdigest()
                          for name in ("protocol.json", "run.py")}
    return {
        "protocol_sha256": sha256(protocol_bytes).hexdigest(),
        "frozen_file_sha256": frozen_code_hashes,
        "loss_threshold_usd": LIMIT, "maximum_exceedance_probability": ALPHA,
        "controls": protocol["controls"], "scenarios": outputs,
        "first_adverse_selected_cap_boundary_up_to_100_bps": boundary_checks,
        "verification": {
            "control_policy_haircut_epsilon_scenario_rows": len(outputs),
            "calendar_cap_risk_values_checked": risk_checks,
            "independent_feasible_vertex_oracle_checks": vertex_checks,
            "epsilon_zero_checks_against_R28_planes": reference_checks,
            "epsilon_zero_checks_against_branch_mass_imbalance_eta0": branch_reference_checks,
            "first_boundary_sweeps": len(protocol["controls"]) * len(protocol["policies"]) * len(haircuts),
            "selected_cap_boundaries_found": len(boundary_checks)
        },
        "scope_limit": "Terminal residual valuation sensitivity for already-computed books only; it does not calibrate pre-signal prices, status, execution, or cash eligibility."
    }

def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = compute()
    output = (json.dumps(result, indent=2, default=str) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != output:
            raise SystemExit("result.json differs")
    else:
        target.write_bytes(output)
    print(json.dumps(result["verification"], sort_keys=True))

if __name__ == "__main__":
    main()
