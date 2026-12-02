"""Повторить границы ожидаемого эффекта прогноза при изменении массы режима."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
REFERENCE_MASS = Q(4, 9)


def source_inputs(protocol):
    results = {}
    for path, digest in protocol["input_sha256"].items():
        raw = (ROOT / path).read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError(f"Imported result differs: {path}")
        results[path.split("/")[0]] = json.loads(raw)
    return results


def vertices(by_regime, outside_splits):
    for left, right in outside_splits:
        weights = {"0": left, "2": right}
        active = [key for key, weight in weights.items() if weight]
        denominator = weights[active[0]].denominator
        for rows in product(*(by_regime[key] for key in ["1", *active])):
            tail, *other = rows
            delta = sum(weights[row["regime"]] * Q(row["ml_minus_fixed_nav_usd"]) for row in other)
            ratio = Q(1)
            for row in other:
                ratio *= Q(row["ml_over_fixed_nav_ratio"]) ** int(weights[row["regime"]] * denominator)
            yield {
                "outside_nav": delta, "tail_nav": Q(tail["ml_minus_fixed_nav_usd"]),
                "outside_log_basis": ratio, "outside_log_denominator": denominator,
                "tail_log_basis": Q(tail["ml_over_fixed_nav_ratio"]),
                "tail_access": tail["access"],
                "outside_access": {row["regime"]: row["access"] for row in other},
                "outside_conditional_weights": weights,
            }


def nav_value(vertex, w):
    return (1 - w) * vertex["outside_nav"] + w * vertex["tail_nav"]


def log_basis(vertex, w):
    return (vertex["outside_log_basis"] ** (w.denominator - w.numerator)
            * vertex["tail_log_basis"] ** (vertex["outside_log_denominator"] * w.numerator))


def decimal(value):
    return Decimal(value.numerator) / Decimal(value.denominator)


def log_endpoints(vertex):
    left = decimal(vertex["outside_log_basis"]).ln() * 100 / vertex["outside_log_denominator"]
    right = decimal(vertex["tail_log_basis"]).ln() * 100
    return left, right


def bound(rows, metric, extrema):
    keys = ("outside_nav", "tail_nav") if metric == "nav" else ("outside_log_basis", "tail_log_basis")
    endpoints = tuple(extrema(row[key] for row in rows) for key in keys)
    best = next(row for row in rows if tuple(row[key] for key in keys) == endpoints)
    evaluate = nav_value if metric == "nav" else log_basis
    probes = (Q(0), Q(1, 4), REFERENCE_MASS, Q(3, 4), Q(1))
    for w in probes:
        assert evaluate(best, w) == extrema(evaluate(row, w) for row in rows)
    left, right = endpoints if metric == "nav" else log_endpoints(best)
    assert right < 0
    if left < 0:
        zero = None
        negative = "all"
    else:
        zero = left / (left - right)
        negative = "strictly_above_zero_crossing"
    output = {"at_w_0": left, "at_w_1": right, "zero_crossing": zero,
              "strict_negative_range": negative, "witness": best}
    if zero is not None and metric == "log":
        if zero == 0:
            assert log_basis(best, Q(0)) == 1
        else:
            floor = int(zero * 1000)
            lower, upper = Q(floor, 1000), Q(floor + 1, 1000)
            assert log_basis(best, lower) > 1 > log_basis(best, upper)
            output["rational_sign_bracket"] = [lower, upper]
    return output, best


def panel_case(rows, panel, fixed_ratio):
    result, witnesses = {}, {}
    for metric in ("nav", "log"):
        result[metric], witnesses[metric] = {}, {}
        for label, extrema in (("lower", min), ("upper", max)):
            result[metric][label], witnesses[metric][label] = bound(rows, metric, extrema)
    for label in ("lower", "upper"):
        nav = nav_value(witnesses["nav"][label], REFERENCE_MASS)
        product_4_9 = log_basis(witnesses["log"][label], REFERENCE_MASS)
        left, right = log_endpoints(witnesses["log"][label])
        log_value = left * decimal(1 - REFERENCE_MASS) + right * decimal(REFERENCE_MASS)
        if fixed_ratio:
            assert nav == Q(panel["expected_nav_difference_bounds_usd"][label])
            expected = Q(panel["expected_log_ratio_bounds"][f"{label}_product_exact"])
            assert product_4_9 == expected ** 5
        result["nav"][label]["at_w_4_9"] = nav
        result["log"][label]["at_w_4_9"] = log_value
    return result


def paired_tail_comparison(bounds, tail_inputs):
    free = bounds["free_outside_ratio"]
    nav_zero = free["nav"]["upper"]["zero_crossing"]
    log_bracket = free["log"]["upper"]["rational_sign_bracket"]
    assert log_bracket[-1] < nav_zero
    tails = {}
    for level, row in tail_inputs["tail_masses"].items():
        alpha = Q(row["alpha"])
        es_zero = Q(row["checks"]["w_es_zero"]["w"])
        at_alpha = Q(row["checks"]["w_alpha"]["paired_var_difference_usd"])
        assert 0 < es_zero < alpha < nav_zero < REFERENCE_MASS
        assert at_alpha < 0 and Q(row["checks"]["w_es_zero"]["paired_es_difference_usd"]) == 0
        tails[level] = {"strict_positive_var_above": alpha, "strict_positive_es_above": es_zero,
                        "min_var_difference_at_alpha_usd": at_alpha}
    return {"tail_conditions": tails, "strict_joint_deterioration_above_w": nav_zero}


def calculate():
    raw_protocol = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(raw_protocol)
    source = source_inputs(protocol)
    accepted = source["forecast_growth_robustness"]
    assert accepted["verified_unique_books"] == 36
    laws = {"fixed_outside_ratio": [(Q(1, 5), Q(4, 5))],
            "free_outside_ratio": [(Q(1), Q(0)), (Q(0), Q(1))]}
    results, joint = {}, {}
    with localcontext() as context:
        context.prec = 60
        for name, panel in accepted["panels"].items():
            groups = {regime: [row for row in panel["leaf_values"] if row["regime"] == regime]
                      for regime in ("0", "1", "2")}
            assert all(len(group) == 3 for group in groups.values())
            results[name] = {law: panel_case(list(vertices(groups, splits)), panel, law == "fixed_outside_ratio")
                             for law, splits in laws.items()}
            joint[name] = paired_tail_comparison(
                results[name], source["regime_mass_sensitivity"]["comparisons"][name]
            )
    return {
        "protocol_sha256": sha256(raw_protocol).hexdigest(),
        "reference_w": REFERENCE_MASS,
        "nav_unit": "USD",
        "log_unit": "log percentage points",
        "panels": results,
        "free_outside_ratio_joint_comparison": joint,
    }


def main():
    if not __debug__:
        raise SystemExit("Для проверок требуется Python без -O")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = (json.dumps(calculate(), ensure_ascii=False, indent=2, default=str) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != rendered:
            raise SystemExit("result.json differs")
    else:
        target.write_bytes(rendered)
    print("Three panels, two law classes, four extremum functions per case: verified")


if __name__ == "__main__":
    main()
