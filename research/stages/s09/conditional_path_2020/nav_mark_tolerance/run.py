"""Точный допуск конечных NAV по замороженным книгам S09."""

from argparse import ArgumentParser
from fractions import Fraction as Q
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from itertools import product
import json
from pathlib import Path
import sys
from typing import NamedTuple


HERE = Path(__file__).resolve().parent
S09 = HERE.parent
PROTOCOL_SHA256 = "2d1a9071f8e18dd410269b201cbeccd0a37e5f8db80e965b3b4ba3fd5b08757d"
ACCESS_RUN_SHA256 = "2e2959227fc5390e3112ef3e3c69603c447de08c3e1307c1016601be9db4874f"
STRESS = "1"
OUTSIDE = ("0", "2")
STRESS_MASS = Q(4, 9)
TAIL_MASSES = (Q(1, 20), Q(1, 100))
EPSILONS = (Q(0), Q(1, 2), Q(1))


class Atom(NamedTuple):
    regime: str
    ml_leaf: str
    fixed_leaf: str
    mass: Q


class State(NamedTuple):
    law: tuple[Atom, ...]
    ml_nav: Q
    fixed_nav: Q

    def nav_delta(self, eta=Q(0)):
        return (1 + eta) * self.ml_nav - (1 - eta) * self.fixed_nav

    def nav_root(self):
        return (self.fixed_nav - self.ml_nav) / (self.fixed_nav + self.ml_nav)


def exact(value):
    return f"{value.numerator}/{value.denominator}"


def checked_bytes(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"SHA-256 differs: {path}")
    return raw


def load_inputs():
    protocol = json.loads(checked_bytes(HERE / "protocol.json", PROTOCOL_SHA256))
    inputs = {
        name: json.loads(checked_bytes(S09 / name, digest))
        for name, digest in protocol["baseline_inputs_sha256"].items()
    }
    access_protocol = inputs["access_law_sensitivity/protocol.json"]
    joint = inputs["joint_market_access_sensitivity/result.json"]
    books = access_protocol["book_sha256_relative_to_s09_root"]
    if len(books) != 36 or joint["verified_unique_books"] != len(books):
        raise ValueError("Expected 36 frozen books")
    for path, digest in books.items():
        checked_bytes(S09 / path, digest)

    loader_path = S09 / "access_law_sensitivity/run.py"
    loader = spec_from_file_location("nav_tolerance_access_law", loader_path)
    if loader is None or loader.loader is None:
        raise RuntimeError(f"Cannot load frozen reader: {loader_path}")
    reader = module_from_spec(loader)
    raw = checked_bytes(loader_path, ACCESS_RUN_SHA256)
    exec(compile(raw, str(loader_path), "exec"), reader.__dict__)
    reader.verify_protocol(access_protocol)
    panels = reader.load_frozen_leaf_navs(access_protocol)
    if set(panels) != set(access_protocol["panels"]) or set(panels) != set(joint["panels"]):
        raise ValueError("Frozen panels differ")
    return access_protocol, joint, panels


def coupling_vertices(support, epsilon):
    diagonal = [(leaf, leaf) for leaf in support]
    off_diagonal = [(ml, fixed) for ml, fixed in product(support, repeat=2) if ml != fixed]
    if epsilon == 0:
        return [((ml, fixed, Q(1)),) for ml, fixed in diagonal]
    if epsilon == 1:
        return [((ml, fixed, Q(1)),) for ml, fixed in diagonal + off_diagonal]
    return (
        [((ml, fixed, Q(1)),) for ml, fixed in diagonal]
        + [
            ((*same, 1 - epsilon), (*different, epsilon))
            for same, different in product(diagonal, off_diagonal)
        ]
    )


def law_vertices(vertices):
    for outside in OUTSIDE:
        for stress_vertex, outside_vertex in product(vertices, repeat=2):
            regimes = (
                (STRESS, STRESS_MASS, stress_vertex),
                (outside, 1 - STRESS_MASS, outside_vertex),
            )
            yield tuple(
                Atom(regime, ml, fixed, regime_mass * conditional_mass)
                for regime, regime_mass, vertex in regimes
                for ml, fixed, conditional_mass in vertex
            )


def witness(law):
    return [
        {
            "regime": atom.regime,
            "ml_leaf": atom.ml_leaf,
            "fixed_leaf": atom.fixed_leaf,
            "unconditional_mass_exact": exact(atom.mass),
        }
        for atom in law
    ]


def verify_baseline(nav, vertices, baseline, reference):
    regime_uppers = {
        regime: max(
            sum(
                mass * (nav["ml"][regime, ml] - nav["fixed"][regime, fixed])
                for ml, fixed, mass in vertex
            )
            for vertex in vertices
        )
        for regime in (*OUTSIDE, STRESS)
    }
    outside_upper = max(regime_uppers[regime] for regime in OUTSIDE)
    reference_upper = (
        STRESS_MASS * Q(reference["worst_regime_upper_usd"])
        + (1 - STRESS_MASS) * Q(reference["outside_upper_usd"])
    )
    if (
        regime_uppers != {key: Q(value) for key, value in reference["regime_upper_usd"].items()}
        or outside_upper != Q(reference["outside_upper_usd"])
        or baseline != reference_upper
    ):
        raise ValueError("Baseline NAV envelope differs from the frozen joint result")
    return {
        "regime_uppers_usd_exact": {key: exact(value) for key, value in regime_uppers.items()},
        "outside_upper_usd_exact": exact(outside_upper),
        "matches_frozen_joint_result": True,
    }


def log_product(nav, law, exponent):
    result = Q(1)
    for regime, ml, fixed, mass in law:
        power = mass * exponent
        if power.denominator != 1:
            raise ValueError("Log comparison needs a common weight denominator")
        result *= (nav["ml"][regime, ml] / nav["fixed"][regime, fixed]) ** power.numerator
    return result


def verify_log(nav, states, eta, exponent):
    baseline_product, law = max(
        ((log_product(nav, state.law, exponent), state.law) for state in states),
        key=lambda item: item[0],
    )
    at_gate = baseline_product * ((1 + eta) / (1 - eta)) ** exponent
    return {
        "common_exponent": exponent,
        "baseline_max_product_exact": exact(baseline_product),
        "gate_max_product_exact": exact(at_gate),
        "gate_sign": (at_gate > 1) - (at_gate < 1),
        "maximizing_law": witness(law),
    }


def tail_gate(nav, eta, support):
    separation = {
        arm: min(nav[arm][regime, leaf] for regime in OUTSIDE for leaf in support)
        - max(nav[arm][STRESS, leaf] for leaf in support)
        for arm in ("ml", "fixed")
    }
    ml_leaf = max(support, key=lambda leaf: nav["ml"][STRESS, leaf])
    fixed_leaf = min(support, key=lambda leaf: nav["fixed"][STRESS, leaf])
    ml_nav = (1 + eta) * nav["ml"][STRESS, ml_leaf]
    fixed_nav = (1 - eta) * nav["fixed"][STRESS, fixed_leaf]
    lower = fixed_nav - ml_nav
    separated = all(gap > 0 for gap in separation.values()) and STRESS_MASS > max(TAIL_MASSES)
    return {
        "stress_separation_at_eta_zero_usd_exact": {arm: exact(gap) for arm, gap in separation.items()},
        "stress_contains_both_tails": separated,
        "stress_max_ml_nav": {"leaf": ml_leaf, "shocked_usd_exact": exact(ml_nav)},
        "stress_min_fixed_nav": {"leaf": fixed_leaf, "shocked_usd_exact": exact(fixed_nav)},
        "risk_delta_lower_usd_exact": exact(lower) if separated else None,
        "all_four_risk_deltas_strictly_positive": separated and lower > 0,
    }


def summarize(nav, support, epsilon, reference):
    vertices = coupling_vertices(support, epsilon)
    states = [
        State(
            law,
            sum((atom.mass * nav["ml"][atom.regime, atom.ml_leaf] for atom in law), Q(0)),
            sum((atom.mass * nav["fixed"][atom.regime, atom.fixed_leaf] for atom in law), Q(0)),
        )
        for law in law_vertices(vertices)
    ]
    baseline_max = max(states, key=State.nav_delta)
    baseline_checks = verify_baseline(nav, vertices, baseline_max.nav_delta(), reference)
    root_witness = min(states, key=State.nav_root)
    root = root_witness.nav_root()
    if (root > 0) != (baseline_max.nav_delta() < 0):
        raise ValueError("Minimum NAV root disagrees with the strict baseline sign")

    gate_eta = max(root, Q(0))
    root_upper = None
    interior = None
    if root >= 0:
        root_upper = max(state.nav_delta(root) for state in states)
        if root_upper != 0 or root_witness.nav_delta(root) != 0:
            raise ValueError("Minimum NAV root does not give an attainable zero")
    if root > 0:
        mid = root / 2
        mid_upper = max(state.nav_delta(mid) for state in states)
        if mid_upper >= 0:
            raise ValueError("NAV midpoint is not strictly below zero")
        interior = {"eta_exact": exact(mid), "nav_delta_upper_usd_exact": exact(mid_upper)}

    exponent = STRESS_MASS.denominator * epsilon.denominator
    log = verify_log(nav, states, gate_eta, exponent)
    tails = tail_gate(nav, gate_eta, support)
    simultaneous = root > 0 and log["gate_sign"] < 0 and tails["all_four_risk_deltas_strictly_positive"]
    return {
        "coupling_vertices_per_regime": len(vertices),
        "global_vertices": len(states),
        "nav": {
            "baseline_upper_usd_exact": exact(baseline_max.nav_delta()),
            "baseline_checks": baseline_checks,
            "baseline_maximizing_law": witness(baseline_max.law),
            "has_strict_baseline": root > 0,
            "minimum_signed_root_exact": exact(root),
            "eta_nav_boundary_exact": exact(root) if root >= 0 else None,
            "at_boundary_upper_usd_exact": exact(root_upper) if root_upper is not None else None,
            "interior_check": interior,
            "minimum_root_witness": {
                "law": witness(root_witness.law),
                "baseline_expected_ml_nav_usd_exact": exact(root_witness.ml_nav),
                "baseline_expected_fixed_nav_usd_exact": exact(root_witness.fixed_nav),
            },
        },
        "secondary_gate_eta_exact": exact(gate_eta),
        "expected_log": log,
        "var_and_es": tails,
        "eta_all_six_boundary_exact": exact(root) if simultaneous else None,
    }


def calculate():
    protocol, joint, panels = load_inputs()
    support = protocol["conditional_support"]
    results = {
        panel: {
            exact(epsilon): summarize(
                nav,
                support,
                epsilon,
                joint["panels"][panel]["nav"]["epsilon_probes"][exact(epsilon)],
            )
            for epsilon in EPSILONS
        }
        for panel, nav in panels.items()
    }
    across_panels = {}
    for epsilon in EPSILONS:
        probe = exact(epsilon)
        roots = {
            panel: Q(probes[probe]["nav"]["minimum_signed_root_exact"])
            for panel, probes in results.items()
        }
        root = min(roots.values())
        all_gates = all(probes[probe]["eta_all_six_boundary_exact"] is not None for probes in results.values())
        across_panels[probe] = {
            "minimum_signed_root_exact": exact(root),
            "limiting_panels": [panel for panel, value in roots.items() if value == root],
            "eta_all_six_boundary_exact": exact(root) if all_gates else None,
        }
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "frozen_loader_sha256": ACCESS_RUN_SHA256,
        "verified_unique_books": len(protocol["book_sha256_relative_to_s09_root"]),
        "stress_mass_exact": exact(STRESS_MASS),
        "tail_masses_exact": [exact(mass) for mass in TAIL_MASSES],
        "panels": results,
        "across_all_three_panels": across_panels,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = (json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != result:
            raise SystemExit("nav_mark_tolerance result.json differs")
        print("nav_mark_tolerance result.json: OK")
    else:
        target.write_bytes(result)
        print("nav_mark_tolerance result.json: written")


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
