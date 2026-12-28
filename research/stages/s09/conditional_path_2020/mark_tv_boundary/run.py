"""Точная граница TV при допуске конечных NAV по книгам S09."""

from argparse import ArgumentParser
from fractions import Fraction as Q
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path
import sys
from typing import NamedTuple


HERE = Path(__file__).resolve().parent
S09 = HERE.parent
PROTOCOL_SHA256 = "54457d178d8d456d8d0eaa0644eea9099431d9f4eff0e7987f1a452dc93a6c4e"
ACCESS_RUN_SHA256 = "2e2959227fc5390e3112ef3e3c69603c447de08c3e1307c1016601be9db4874f"
OUTSIDE = ("0", "2")
STRESS = "1"
REGIMES = ("0", "1", "2")
PROBES = (Q(0), Q(1, 2), Q(1))
LOG_TERMS = 29
LOG_SCALE = 10**65


class Extrema(NamedTuple):
    diagonal_pair: tuple[str, str]
    off_diagonal_pair: tuple[str, str]
    diagonal: Q
    off_diagonal: Q

    def at(self, epsilon):
        return self.diagonal + epsilon * max(self.off_diagonal - self.diagonal, Q(0))

    def mismatch(self, epsilon):
        return epsilon if self.off_diagonal > self.diagonal else Q(0)


def exact(value):
    return f"{value.numerator}/{value.denominator}"


def checked_bytes(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"SHA-256 differs: {path}")
    return raw


def load_inputs():
    protocol = json.loads(checked_bytes(HERE / "protocol.json", PROTOCOL_SHA256))
    sources = {
        name: json.loads(checked_bytes(S09 / name, digest))
        for name, digest in protocol["fixed_source_sha256"].items()
    }
    access = sources["access_law_sensitivity/protocol.json"]
    joint = sources["joint_market_access_sensitivity/result.json"]
    direct = sources["nav_mark_tolerance/result.json"]
    manifest = access["book_sha256_relative_to_s09_root"]
    if (
        len(manifest) != 36
        or joint["verified_unique_books"] != len(manifest)
        or direct["verified_unique_books"] != len(manifest)
        or direct["protocol_sha256"] != protocol["fixed_source_sha256"]["nav_mark_tolerance/protocol.json"]
    ):
        raise ValueError("Frozen sources disagree on the 36-book input")
    for path, digest in manifest.items():
        checked_bytes(S09 / path, digest)

    path = S09 / "access_law_sensitivity/run.py"
    raw = checked_bytes(path, ACCESS_RUN_SHA256)
    spec = spec_from_file_location("mark_tv_access_law", path)
    if spec is None:
        raise RuntimeError(f"Cannot load frozen reader: {path}")
    reader = module_from_spec(spec)
    exec(compile(raw, str(path), "exec"), reader.__dict__)
    reader.verify_protocol(access)
    panels = reader.load_frozen_leaf_navs(access)
    if set(panels) != set(joint["panels"]) or set(panels) != set(direct["panels"]):
        raise ValueError("Frozen panels differ")
    return protocol, access["conditional_support"], panels, joint, direct


def extrema(nav, support, regime, ratio):
    pairs = {}
    for ml, fixed in product(support, repeat=2):
        mv, fv = nav["ml"][regime, ml], nav["fixed"][regime, fixed]
        pairs[ml, fixed] = mv / fv if ratio else mv - fv
    diag = max((pair for pair in pairs if pair[0] == pair[1]), key=pairs.__getitem__)
    off = max((pair for pair in pairs if pair[0] != pair[1]), key=pairs.__getitem__)
    return Extrema(diag, off, pairs[diag], pairs[off])


def nav_lines(regime_extrema, stress_mass, epsilon):
    return {
        outside: stress_mass * regime_extrema[STRESS].at(epsilon)
        + (1 - stress_mass) * regime_extrema[outside].at(epsilon)
        for outside in OUTSIDE
    }


def region(kind, right):
    return {
        "kind": kind,
        "right_endpoint_exact": exact(right) if right is not None else None,
        "right_endpoint_included": kind == "full",
    }


def nav_region(start, end):
    if max(start.values()) >= 0:
        return region("empty", None)
    roots = [
        -start[outside] / (end[outside] - start[outside])
        for outside in OUTSIDE
        if end[outside] >= 0
    ]
    return region("open_boundary", min(roots)) if roots else region("full", Q(1))


def intersect_tv(regions):
    proven = [item for item in regions if item is not None]
    if any(item["kind"] == "empty" for item in proven):
        return region("empty", None)
    if len(proven) != len(regions):
        return None
    bounds = [Q(item["right_endpoint_exact"]) for item in proven if item["kind"] == "open_boundary"]
    return region("open_boundary", min(bounds)) if bounds else region("full", Q(1))


def verify_and_save_nav(terms, stress_mass, tv_region, epsilon, start, end):
    lines = nav_lines(terms, stress_mass, epsilon)
    outside = max(lines, key=lines.__getitem__)
    witness = {
        "epsilon_exact": exact(epsilon),
        "outside_regime": outside,
        "upper_usd_exact": exact(lines[outside]),
        "conditional_couplings": {
            regime: {
                "diag_ml_fixed": terms[regime].diagonal_pair,
                "off_ml_fixed": terms[regime].off_diagonal_pair,
                "off_diagonal_mass_exact": exact(terms[regime].mismatch(epsilon)),
            }
            for regime in (STRESS, outside)
        },
    }
    side_checks = {}
    if tv_region["kind"] == "open_boundary":
        if lines[outside] != 0:
            raise ValueError("NAV root does not give an attainable zero")
        for name, probe, sign in (
            ("below", epsilon / 2, -1),
            ("above", (1 + epsilon) / 2, 1),
        ):
            if probe == epsilon:
                continue
            upper = max(nav_lines(terms, stress_mass, probe).values())
            if sign * upper <= 0:
                raise ValueError(f"NAV envelope has the wrong sign {name} the root")
            side_checks[name] = {"epsilon_exact": exact(probe), "upper_usd_exact": exact(upper)}
    return {
        "outside_lines_endpoints_usd_exact": {
            "0/1": {key: exact(value) for key, value in start.items()},
            "1/1": {key: exact(value) for key, value in end.items()},
        },
        "nav_region_pair_extrema": {
            key: {
                "diag_ml_fixed": value.diagonal_pair,
                "off_ml_fixed": value.off_diagonal_pair,
                "diag_delta_usd_exact": exact(value.diagonal),
                "off_delta_usd_exact": exact(value.off_diagonal),
            }
            for key, value in terms.items()
        },
        "evaluation_witness": witness,
        "boundary_sign_checks": side_checks,
    }


@cache
def log_bounds(ratio):
    z = (ratio - 1) / (ratio + 1)
    partial = 2 * sum(z**(2 * k + 1) / (2 * k + 1) for k in range(LOG_TERMS))
    first_omitted = 2 * LOG_TERMS + 1
    radius = 2 * abs(z)**first_omitted / (first_omitted * (1 - z * z))
    lower = Q((LOG_SCALE * (partial - radius)) // 1, LOG_SCALE)
    upper = Q(-((-LOG_SCALE * (partial + radius)) // 1), LOG_SCALE)
    return lower, upper


def regime_log_bounds(terms, epsilon):
    mismatch = terms.mismatch(epsilon)
    diag = log_bounds(terms.diagonal)
    off = log_bounds(terms.off_diagonal)
    return tuple((1 - mismatch) * d + mismatch * o for d, o in zip(diag, off))


def log_gate(terms, stress_mass, epsilon):
    stress = regime_log_bounds(terms[STRESS], epsilon)
    other = {outside: regime_log_bounds(terms[outside], epsilon) for outside in OUTSIDE}
    lines = {
        regime: tuple(stress_mass * s + (1 - stress_mass) * o for s, o in zip(stress, interval))
        for regime, interval in other.items()
    }
    lower, upper = (max(endpoint) for endpoint in zip(*lines.values()))
    return {
        "max_unscaled_log_interval_exact": [exact(lower), exact(upper)],
        "outside_lines_unscaled_log_intervals_exact": {
            regime: [exact(bound) for bound in interval] for regime, interval in lines.items()
        },
        "strictly_negative": upper < 0,
    }


def tail_gate(nav, support, stress_mass):
    separation = {
        arm: min(nav[arm][outside, leaf] for outside in OUTSIDE for leaf in support)
        - max(nav[arm][STRESS, leaf] for leaf in support)
        for arm in ("ml", "fixed")
    }
    fixed_min = min(nav["fixed"][STRESS, leaf] for leaf in support)
    ml_max = max(nav["ml"][STRESS, leaf] for leaf in support)
    gap = fixed_min - ml_max
    separated = stress_mass > Q(1, 20) and min(separation.values()) > 0
    return {
        "stress_vs_outside_separation_usd_exact": {arm: exact(value) for arm, value in separation.items()},
        "stress_contains_both_tails": separated,
        "stress_max_ml_nav_usd_exact": exact(ml_max),
        "stress_min_fixed_nav_usd_exact": exact(fixed_min),
        "cross_policy_gap_usd_exact": exact(gap),
        "all_four_risk_deltas_strictly_positive": separated and gap > 0,
    }


def check_joint_baseline(nav_terms, log_terms, nav, tail, tv_region, joint, joint_tail):
    prior = joint["growth_threshold_comparison"]["at_w_4_9_free_outside"]
    root = tv_region["right_endpoint_exact"] if tv_region["kind"] == "open_boundary" else None
    if (
        root != prior["epsilon_root"]
        or nav["outside_lines_endpoints_usd_exact"] != prior["nav_upper_by_outside_regime_at_eps_endpoints"]
        or tail["cross_policy_gap_usd_exact"] != joint_tail["strict_cross_policy_gap_usd"]
        or tail["stress_contains_both_tails"] != joint_tail["worst_regime_separated_from_regimes_0_and_2"]
    ):
        raise ValueError("Unshocked TV result does not match the joint baseline")
    for key, reference in joint["nav"]["epsilon_probes"].items():
        epsilon = Q(key)
        for regime in REGIMES:
            if nav_terms[regime].at(epsilon) != Q(reference["regime_upper_usd"][regime]):
                raise ValueError(f"Unshocked regime NAV differs at {key}, regime {regime}")
            lower, upper = regime_log_bounds(log_terms[regime], epsilon)
            center = Q(joint["expected_log"]["epsilon_probes"][key]["regime_upper_unscaled_log"][regime])
            if not lower <= center <= upper:
                raise ValueError(f"Unshocked regime log interval differs at {key}, regime {regime}")
    return list(joint["nav"]["epsilon_probes"])


def inside_tv(tv_region, epsilon):
    if tv_region["kind"] == "full":
        return True
    return tv_region["kind"] == "open_boundary" and epsilon < Q(tv_region["right_endpoint_exact"])


def check_direct(terms, stress_mass, eta, tv_region, six_region, direct):
    checks = {}
    for epsilon in PROBES:
        key = exact(epsilon)
        prior = direct[key]
        prior_nav = eta < Q(prior["nav"]["minimum_signed_root_exact"])
        prior_six_boundary = prior["eta_all_six_boundary_exact"]
        prior_six = prior_six_boundary is not None and eta < Q(prior_six_boundary)
        upper = max(nav_lines(terms, stress_mass, epsilon).values())
        if prior_nav != (upper < 0) or prior_nav != inside_tv(tv_region, epsilon):
            raise ValueError(f"Direct NAV mark-tolerance result differs at epsilon={epsilon}, eta={eta}")
        if six_region is not None and prior_six != inside_tv(six_region, epsilon):
            raise ValueError(f"Direct joint mark-tolerance result differs at epsilon={epsilon}, eta={eta}")
        checks[key] = {"strict_nav": prior_nav, "strict_all_six": prior_six, "upper_usd_exact": exact(upper)}
    return checks


def summarize(unshocked, support, stress_mass, eta, joint, joint_tail, direct):
    nav = {
        arm: {key: value * scale for key, value in unshocked[arm].items()}
        for arm, scale in (("ml", 1 + eta), ("fixed", 1 - eta))
    }
    nav_terms = {regime: extrema(nav, support, regime, ratio=False) for regime in REGIMES}
    log_terms = {regime: extrema(nav, support, regime, ratio=True) for regime in REGIMES}
    start = nav_lines(nav_terms, stress_mass, Q(0))
    end = nav_lines(nav_terms, stress_mass, Q(1))
    tv_region = nav_region(start, end)
    evaluation_epsilon = Q(tv_region["right_endpoint_exact"] or 0)
    nav_evidence = verify_and_save_nav(nav_terms, stress_mass, tv_region, evaluation_epsilon, start, end)
    log = log_gate(log_terms, stress_mass, evaluation_epsilon)
    tail = tail_gate(nav, support, stress_mass)
    six_region = None
    if tv_region["kind"] == "empty" or (log["strictly_negative"] and tail["all_four_risk_deltas_strictly_positive"]):
        six_region = tv_region
    return {
        "eta_exact": exact(eta),
        "nav_strict_tv_region": tv_region,
        "all_six_strict_tv_region": six_region,
        "secondary_gate_epsilon_exact": exact(evaluation_epsilon),
        "nav": nav_evidence,
        "expected_log": log,
        "var_and_es": tail,
        "direct_eta_checks": check_direct(nav_terms, stress_mass, eta, tv_region, six_region, direct),
        "unshocked_joint_probes_checked": (
            check_joint_baseline(nav_terms, log_terms, nav_evidence, tail, tv_region, joint, joint_tail)
            if eta == 0 else None
        ),
    }


def calculate():
    protocol, support, panels, joint, direct = load_inputs()
    controls = protocol["controls"]
    stress_mass = Q(controls["stress_regime_weight"])
    results = {
        panel: {
            str(bps): summarize(
                nav,
                support,
                stress_mass,
                Q(bps, 10_000),
                joint["panels"][panel],
                joint["tail_metrics"][panel],
                direct["panels"][panel],
            )
            for bps in controls["mark_error_bps"]
        }
        for panel, nav in panels.items()
    }
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "frozen_loader_sha256": ACCESS_RUN_SHA256,
        "verified_unique_books": direct["verified_unique_books"],
        "stress_mass_exact": exact(stress_mass),
        "rational_log_series_terms": LOG_TERMS,
        "panels": results,
        "all_six_across_three_panels": {
            str(bps): intersect_tv([probes[str(bps)]["all_six_strict_tv_region"] for probes in results.values()])
            for bps in controls["mark_error_bps"]
        },
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = (json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != result:
            raise SystemExit("mark_tv_boundary result.json differs")
        print("mark_tv_boundary result.json: OK")
    else:
        target.write_bytes(result)
        print("mark_tv_boundary result.json: written")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
