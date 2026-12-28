"""Exact expected NAV and log-ratio bounds on frozen S09 forecast books."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
S09 = HERE.parent
sys.path.insert(0, str(S09 / "forecast_tail_robustness"))
import audit

REGIME_ORDER = ("0", "1", "2")

def sign_fraction(value):
    return "positive" if value > 1 else "negative" if value < 1 else "zero"

def decimal_ln_fraction(value, multiplier, divisor):
    if value <= 0:
        raise ValueError("Log argument must be positive")
    with localcontext() as context:
        context.prec = 50
        argument = Decimal(value.numerator) / Decimal(value.denominator)
        result = Decimal(multiplier) * argument.ln() / Decimal(divisor)
        return str(+result)

def verify_sources(protocol):
    for path, digest in protocol["source_sha256_relative_to_s09_root"].items():
        actual = sha256((S09 / path).read_bytes()).hexdigest()
        if actual != digest:
            raise ValueError(f"Frozen source digest differs: {path}")

def access_family(panel_name):
    if panel_name == "series_R26":
        return "series", panel_name
    return "separated", panel_name.removeprefix("separated_")

def mixture_product(ratios, protocol, family):
    declared = protocol["original_within_regime_mixture"]
    weights = {"published": Q(declared["published"]),
               f"{family}_0": Q(declared["family_0"]),
               f"{family}_1": Q(declared["family_1"])}
    masses = {key: Q(value) for key, value in protocol["fixed_regime_weights"].items()}
    product_value = Q(1)
    for regime in REGIME_ORDER:
        for access, weight in weights.items():
            exponent = masses[regime] * weight * 36
            if exponent.denominator != 1:
                raise ValueError("Original-mixture log exponent does not clear to integer")
            product_value *= ratios[regime, access] ** exponent.numerator
    return product_value

def calculate():
    protocol_bytes = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_bytes)
    verify_sources(protocol)
    source_protocol = json.loads((S09 / "forecast_tail_robustness/protocol.json").read_bytes())
    panels = audit.load_inputs(source_protocol)
    expected_books = protocol["book_sha256_relative_to_s09_root"]
    derived_books = {}
    for panel_name, panel in panels.items():
        family, variant = access_family(panel_name)
        for forecast, arm in panel["arms"].items():
            for case in arm["cases"]:
                path = audit.book_path(case, forecast, variant).relative_to(S09)
                derived_books[str(path)] = case["checkpoint_sha256"]
    if derived_books != expected_books or len(derived_books) != 36:
        raise ValueError("Frozen 36-book manifest differs from forecast_tail_robustness inputs")

    regime_masses = {key: Q(value) for key, value in protocol["fixed_regime_weights"].items()}
    expected_regime_masses = {"0": Q(1, 9), "1": Q(4, 9), "2": Q(4, 9)}
    source_masses = {key: Q(value) for key, value in source_protocol["regime_weights"].items()}
    if regime_masses != expected_regime_masses or regime_masses != source_masses:
        raise ValueError("Regime weights must match the frozen 1/9, 4/9, 4/9 law")
    leaf_weights = {key: Q(value) for key, value in protocol["original_within_regime_mixture"].items()}
    expected_leaf_weights = {"published": Q(1, 2), "family_0": Q(1, 4), "family_1": Q(1, 4)}
    if leaf_weights != expected_leaf_weights:
        raise ValueError("Original mixture must match the frozen 1/2, 1/4, 1/4 design")

    verified = set()
    panel_results = {}
    total_vertices = 0
    for panel_name, panel in panels.items():
        family, variant = access_family(panel_name)
        panel_leaf_weights = {"published": Q(leaf_weights["published"]),
                              f"{family}_0": Q(leaf_weights["family_0"]),
                              f"{family}_1": Q(leaf_weights["family_1"])}
        forecasts = protocol["forecasts"]
        fixed, ml = [audit.verify_arm(panel["arms"][forecast], forecast, family, variant, source_protocol, verified)
                     for forecast in forecasts]
        initial = Q(protocol["initial_nav_usd"])
        nav_fixed = {key: initial - loss for key, loss in fixed.items()}
        nav_ml = {key: initial - loss for key, loss in ml.items()}
        if set(nav_fixed) != set(nav_ml) or set(nav_fixed) != {
            (regime, access) for regime in REGIME_ORDER for access in
            ("published", f"{family}_0", f"{family}_1")
        }:
            raise ValueError(f"Incomplete paired NAV leaves in {panel_name}")
        if any(value <= 0 for value in (*nav_fixed.values(), *nav_ml.values())):
            raise ValueError(f"Nonpositive terminal NAV in {panel_name}")

        delta_nav = {key: nav_ml[key] - nav_fixed[key] for key in nav_fixed}
        ratios = {key: nav_ml[key] / nav_fixed[key] for key in nav_fixed}
        accesses = tuple(access for access in ("published", f"{family}_0", f"{family}_1"))
        low_delta = {regime: min(accesses, key=lambda access: delta_nav[regime, access])
                     for regime in REGIME_ORDER}
        high_delta = {regime: max(accesses, key=lambda access: delta_nav[regime, access])
                      for regime in REGIME_ORDER}
        nav_lower = sum(regime_masses[regime] * delta_nav[regime, low_delta[regime]]
                        for regime in REGIME_ORDER)
        nav_upper = sum(regime_masses[regime] * delta_nav[regime, high_delta[regime]]
                        for regime in REGIME_ORDER)

        low_ratio = {regime: min(accesses, key=lambda access: ratios[regime, access])
                     for regime in REGIME_ORDER}
        high_ratio = {regime: max(accesses, key=lambda access: ratios[regime, access])
                      for regime in REGIME_ORDER}
        low_product = ratios["0", low_ratio["0"]] * ratios["1", low_ratio["1"]] ** 4 * ratios["2", low_ratio["2"]] ** 4
        high_product = ratios["0", high_ratio["0"]] * ratios["1", high_ratio["1"]] ** 4 * ratios["2", high_ratio["2"]] ** 4

        vertex_rows = []
        for selected in product(accesses, repeat=3):
            picks = dict(zip(REGIME_ORDER, selected, strict=True))
            vertex_delta = sum(regime_masses[regime] * delta_nav[regime, picks[regime]]
                               for regime in REGIME_ORDER)
            vertex_product = ratios["0", picks["0"]] * ratios["1", picks["1"]] ** 4 * ratios["2", picks["2"]] ** 4
            vertex_rows.append({
                "access_by_regime": picks,
                "expected_nav_difference_usd": vertex_delta,
                "log_product_exact": vertex_product,
                "log_sign_exact": sign_fraction(vertex_product),
                "expected_log_ratio_percentage_points": decimal_ln_fraction(vertex_product, 100, 9)
            })
        total_vertices += len(vertex_rows)
        if len(vertex_rows) != 27:
            raise ValueError("Expected all 27 access vertices")
        if min(row["expected_nav_difference_usd"] for row in vertex_rows) != nav_lower or max(
            row["expected_nav_difference_usd"] for row in vertex_rows
        ) != nav_upper:
            raise ValueError(f"NAV extrema differ from 27-vertex enumeration in {panel_name}")
        if min(row["log_product_exact"] for row in vertex_rows) != low_product or max(
            row["log_product_exact"] for row in vertex_rows
        ) != high_product:
            raise ValueError(f"Log extrema differ from exact ratio enumeration in {panel_name}")

        original_delta = sum(
            regime_masses[regime] * sum(panel_leaf_weights[access] * delta_nav[regime, access]
                                        for access in accesses)
            for regime in REGIME_ORDER
        )
        original_product = mixture_product(ratios, protocol, family)
        prior = json.loads((S09 / "forecast_tail_robustness/result.json").read_bytes())
        panel_results[panel_name] = {
            "leaf_values": [
                {"regime": regime, "access": access, "fixed_nav_usd": nav_fixed[regime, access],
                 "ml_nav_usd": nav_ml[regime, access], "ml_minus_fixed_nav_usd": delta_nav[regime, access],
                 "ml_over_fixed_nav_ratio": ratios[regime, access]}
                for regime in REGIME_ORDER for access in accesses
            ],
            "expected_nav_difference_bounds_usd": {
                "lower": nav_lower, "upper": nav_upper,
                "lower_witness_access_by_regime": low_delta, "upper_witness_access_by_regime": high_delta
            },
            "expected_log_ratio_bounds": {
                "lower_product_exact": low_product, "lower_sign_exact": sign_fraction(low_product),
                "lower_percentage_points": decimal_ln_fraction(low_product, 100, 9),
                "lower_witness_access_by_regime": low_ratio,
                "upper_product_exact": high_product, "upper_sign_exact": sign_fraction(high_product),
                "upper_percentage_points": decimal_ln_fraction(high_product, 100, 9),
                "upper_witness_access_by_regime": high_ratio
            },
            "original_mixture_1_2_1_4_1_4": {
                "expected_nav_difference_usd": original_delta,
                "expected_log_product_exact_denominator_36": original_product,
                "expected_log_sign_exact": sign_fraction(original_product),
                "expected_log_percentage_points": decimal_ln_fraction(original_product, 100, 36)
            },
            "all_27_vertices": vertex_rows,
            "previous_confirmed_paired_var_es_loss_difference_usd": prior["comparisons"][panel_name]["difference_bounds_usd"]
        }

    if len(verified) != 36 or total_vertices != 81:
        raise ValueError(f"Expected 36 unique books and 81 vertices, got {len(verified)} and {total_vertices}")
    return {
        "protocol_sha256": sha256(protocol_bytes).hexdigest(),
        "verified_unique_books": len(verified),
        "verified_book_paths_relative_to_s09_root": sorted(str(path.relative_to(S09)) for path in verified),
        "panel_vertex_count": 27,
        "total_vertex_count": total_vertices,
        "decimal_precision": protocol["decimal_precision"],
        "panels": panel_results
    }

def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = calculate()
    output = (json.dumps(result, indent=2, default=str) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != output:
            raise SystemExit("result.json differs")
        print("result.json: OK")
    else:
        target.write_bytes(output)

if __name__ == "__main__":
    main()
