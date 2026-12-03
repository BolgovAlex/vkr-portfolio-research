"""Совместная верхняя граница эффекта массы режима и TV исполнения S09."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
S09 = HERE.parent
REGIMES = ("0", "1", "2")
PROBES = (Q(0), Q(1, 10), Q(1, 4), Q(1, 2), Q(1))
PRECISION = 115
RADIUS = Decimal("1e-100")


def fraction_text(value):
    return f"{value.numerator}/{value.denominator}"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def decimal_fraction(value):
    if isinstance(value, Decimal):
        return value
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return Decimal(value.numerator) / Decimal(value.denominator)


def decimal_log_fraction(value):
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return decimal_fraction(value).ln()


def signed_enclosure(value):
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return value - RADIUS, value + RADIUS


def exact_regime_nav(row, epsilon):
    diagonal = Q(row["diagonal_max"]["value_usd"])
    off_diagonal = Q(row["off_diagonal_max"]["value_usd"])
    active = row["upper_uses_tv"]
    amount = epsilon if active else Q(0)
    return (1 - amount) * diagonal + amount * off_diagonal


def exact_nav_terms(row):
    diagonal = Q(row["diagonal_max"]["value_usd"])
    off_diagonal = Q(row["off_diagonal_max"]["value_usd"])
    return {
        "diagonal_usd": fraction_text(diagonal),
        "off_diagonal_usd": fraction_text(off_diagonal),
        "uses_tv": row["upper_uses_tv"],
        "diagonal_pair": row["diagonal_max"]["pair"],
        "off_diagonal_pair": row["off_diagonal_max"]["pair"],
    }


def log_terms(row):
    upper = row["upper"]
    diagonal = Q(upper["diagonal_ratio_exact"])
    off_diagonal = Q(upper["off_diagonal_ratio_exact"])
    active = upper["uses_tv"]
    return {
        "diagonal_ratio": fraction_text(diagonal),
        "off_diagonal_ratio": fraction_text(off_diagonal),
        "uses_tv": active,
        "diagonal_pair": upper["diagonal"],
        "off_diagonal_pair": upper["off_diagonal"],
        "diagonal_log": decimal_log_fraction(diagonal),
        "off_diagonal_log": decimal_log_fraction(off_diagonal),
    }


def log_regime_value(terms, epsilon):
    amount = decimal_fraction(epsilon) if terms["uses_tv"] else Decimal(0)
    with localcontext() as ctx:
        ctx.prec = PRECISION
        return ((1 - amount) * terms["diagonal_log"] + amount * terms["off_diagonal_log"])


def import_and_verify_inputs(protocol):
    for relative, expected in protocol["input_sha256"].items():
        actual = sha256((S09 / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Accepted S09 input changed: {relative}")
    growth = load_module("joint_growth_regime_mass", S09 / "growth_regime_mass/run.py")
    access = load_module("joint_access_law_sensitivity", S09 / "access_law_sensitivity/run.py")
    growth_calculated = growth.calculate()
    access_calculated = access.calculate()
    growth_saved = json.loads((S09 / "growth_regime_mass/result.json").read_bytes())
    access_saved = json.loads((S09 / "access_law_sensitivity/result.json").read_bytes())
    if json.loads(json.dumps(growth_calculated, default=str)) != growth_saved:
        raise ValueError("growth_regime_mass result is not reproducible")
    if access_calculated != access_saved:
        raise ValueError("access_law_sensitivity result is not reproducible")
    if access_saved["verified_unique_books"] != 36:
        raise ValueError("Expected the accepted set of 36 books")
    return growth_saved, access_saved


def make_nav_panel(growth_panel, access_panel):
    regimes = access_panel["nav"]["regime_pair_extrema"]
    terms = {regime: exact_nav_terms(regimes[regime]) for regime in REGIMES}
    upper = regimes
    out = {"regime_upper_terms": terms, "epsilon_probes": {}, "checks": {}}
    for epsilon in PROBES:
        values = {r: exact_regime_nav(upper[r], epsilon) for r in REGIMES}
        outside = max(values["0"], values["2"])
        tail = values["1"]
        boundary = outside / (outside - tail) if outside > 0 and tail < 0 else None
        probe = {
            "epsilon": fraction_text(epsilon),
            "regime_upper_usd": {r: fraction_text(values[r]) for r in REGIMES},
            "outside_upper_usd": fraction_text(outside),
            "outside_attaining_regime": "0" if values["0"] >= values["2"] else "2",
            "worst_regime_upper_usd": fraction_text(tail),
            "w_boundary_exact": fraction_text(boundary) if boundary is not None else None,
            "strictly_negative_for": "w > w_boundary_exact" if boundary is not None else "all w in [0,1]",
            "witness": {
                r: {
                    "diagonal_pair": terms[r]["diagonal_pair"],
                    "off_diagonal_pair": terms[r]["off_diagonal_pair"],
                    "mismatch_mass": fraction_text(epsilon if terms[r]["uses_tv"] else Q(0)),
                } for r in REGIMES
            },
        }
        out["epsilon_probes"][fraction_text(epsilon)] = probe

    # eps=0 совпадает с прежней моделью общего закона внутри режима
    old_free = growth_panel["free_outside_ratio"]
    eps0 = out["epsilon_probes"]["0/1"]
    for w in (Q(0), Q(1, 4), Q(4, 9), Q(3, 4), Q(1)):
        value = (1 - w) * Q(eps0["outside_upper_usd"]) + w * Q(eps0["worst_regime_upper_usd"])
        old = (1 - w) * Q(old_free["nav"]["upper"]["at_w_0"]) + w * Q(old_free["nav"]["upper"]["at_w_1"])
        if value != old:
            raise ValueError(f"eps=0 growth NAV cross-check failed at w={w}")
    out["checks"]["eps0_growth_free_outside_w_probes"] = ["0/1", "1/4", "4/9", "3/4", "1/1"]

    # При w=4/9 и отношении внешних масс 1:4 сводим режимные границы с access_law_sensitivity
    w0 = Q(4, 9)
    source_bounds = access_panel["nav"]["bounds"]["upper"]
    accepted_at_0 = Q(source_bounds["epsilon_0_usd"])
    accepted_at_1 = Q(source_bounds["epsilon_1_usd"])
    access_nav_checks = {}
    for epsilon in PROBES:
        fixed_outside = (Q(1, 5) * exact_regime_nav(upper["0"], epsilon)
                         + Q(4, 5) * exact_regime_nav(upper["2"], epsilon))
        tail = exact_regime_nav(upper["1"], epsilon)
        at_original = (1 - w0) * fixed_outside + w0 * tail
        expected = (1 - epsilon) * accepted_at_0 + epsilon * accepted_at_1
        if at_original != expected:
            raise ValueError(f"w=4/9, outside 1:4 NAV cross-check failed at epsilon={epsilon}")
        access_nav_checks[fraction_text(epsilon)] = fraction_text(at_original)
    out["checks"]["access_law_at_w_4_9_outside_1_to_4_nav_usd"] = access_nav_checks
    out["checks"]["eps0_growth_nav_exact"] = "passed"

    # Рост границы по eps следует из точных неотрицательных режимных наклонов
    slopes = {r: Q(terms[r]["off_diagonal_usd"]) - Q(terms[r]["diagonal_usd"])
              if terms[r]["uses_tv"] else Q(0) for r in REGIMES}
    if any(v < 0 for v in slopes.values()) or Q(terms["0"]["diagonal_usd"]) <= 0:
        raise ValueError("Cannot establish monotonic NAV boundary")
    if exact_regime_nav(upper["1"], Q(1)) >= 0:
        raise ValueError("Worst-regime upper NAV must remain negative")
    threshold_min = Q(eps0["outside_upper_usd"]) / (Q(eps0["outside_upper_usd"]) - Q(eps0["worst_regime_upper_usd"]))
    if threshold_min <= Q(1, 20):
        raise ValueError("NAV growth threshold does not exceed the 5% tail mass")
    out["checks"]["boundary_monotone_in_epsilon"] = True
    out["checks"]["minimum_boundary_at_epsilon_0_exact"] = fraction_text(threshold_min)
    out["checks"]["minimum_boundary_exceeds_5_percent"] = True
    return out


def log_at_epsilon(logregimes, epsilon):
    values = {r: log_regime_value(logregimes[r], epsilon) for r in REGIMES}
    outside_regime = "0" if values["0"] >= values["2"] else "2"
    outside, tail = values[outside_regime], values["1"]
    with localcontext() as ctx:
        ctx.prec = PRECISION
        boundary = outside / (outside - tail) if outside > 0 and tail < 0 else Decimal(0)
    return values, outside_regime, outside, tail, boundary


def log_witness(logterms, epsilon):
    return {r: {
        "diagonal_pair": logterms[r]["diagonal_pair"],
        "off_diagonal_pair": logterms[r]["off_diagonal_pair"],
        "mismatch_mass": fraction_text(epsilon if logterms[r]["uses_tv"] else Q(0)),
    } for r in REGIMES}


def make_log_panel(growth_panel, access_panel):
    raw = access_panel["expected_log_ratio"]["regime_pair_extrema"]
    terms = {r: log_terms(raw[r]) for r in REGIMES}
    out = {
        "scale": "100 * E[ln(NAV_ML)] - 100 * E[ln(NAV_fixed)], log percentage points",
        "regime_upper_terms": {r: {
            "diagonal_ratio": terms[r]["diagonal_ratio"],
            "off_diagonal_ratio": terms[r]["off_diagonal_ratio"],
            "uses_tv": terms[r]["uses_tv"],
            "diagonal_pair": terms[r]["diagonal_pair"],
            "off_diagonal_pair": terms[r]["off_diagonal_pair"],
        } for r in REGIMES},
        "epsilon_probes": {}, "checks": {},
        "enclosure": "unscaled natural-log expectation +/- 1e-100; Decimal precision 115, same conservative method as access_law_sensitivity",
    }
    for epsilon in PROBES:
        values, outside_regime, outside, tail, boundary = log_at_epsilon(terms, epsilon)
        with localcontext() as ctx:
            ctx.prec = PRECISION
            at_boundary = outside * (1 - boundary) + tail * boundary
        lo, hi = signed_enclosure(at_boundary)
        if lo > 0 or hi < 0:
            raise ValueError("Computed log boundary fails its enclosure check")
        with localcontext() as ctx:
            ctx.prec = PRECISION
            floor = int(boundary * Decimal(10**40))
        lower, upper = Q(floor, 10**40), Q(floor + 1, 10**40)
        def at_w(w):
            with localcontext() as ctx:
                ctx.prec = PRECISION
                return (1 - decimal_fraction(w)) * outside + decimal_fraction(w) * tail
        low_value, high_value = at_w(lower), at_w(upper)
        low_enclosure, high_enclosure = signed_enclosure(low_value), signed_enclosure(high_value)
        if not (low_enclosure[0] > 0 and high_enclosure[1] < 0):
            raise ValueError(f"Log boundary lacks rational sign bracket at epsilon={epsilon}: {boundary} {lower} {upper} {low_enclosure} {high_enclosure}")
        out["epsilon_probes"][fraction_text(epsilon)] = {
            "epsilon": fraction_text(epsilon),
            "regime_upper_unscaled_log": {r: str(values[r]) for r in REGIMES},
            "outside_upper_unscaled_log": str(outside),
            "outside_attaining_regime": outside_regime,
            "worst_regime_upper_unscaled_log": str(tail),
            "w_boundary_decimal": str(boundary),
            "w_boundary_rational_sign_bracket": [fraction_text(lower), fraction_text(upper)],
            "sign_at_bracket_lower_unscaled": str(low_value),
            "sign_at_bracket_upper_unscaled": str(high_value),
            "strictly_negative_for": "w > log boundary",
            "witness": log_witness(terms, epsilon),
        }

    # При eps=0 общие законы внутри режима дают прежнюю границу массы режима
    old_free = growth_panel["free_outside_ratio"]["log"]["upper"]
    vals0, outreg0, outside0, tail0, _ = log_at_epsilon(terms, Q(0))
    with localcontext() as ctx:
        ctx.prec = PRECISION
        for w in (Q(0), Q(1, 4), Q(4, 9), Q(3, 4), Q(1)):
            total = (1 - decimal_fraction(w)) * outside0 + decimal_fraction(w) * tail0
            expected_growth = (1 - decimal_fraction(w)) * Decimal(str(old_free["at_w_0"])) / Decimal(100) + decimal_fraction(w) * Decimal(str(old_free["at_w_1"])) / Decimal(100)
            if abs(total - expected_growth) > Decimal("1e-55"):
                raise ValueError(f"eps=0 growth log cross-check failed at w={w}")
    out["checks"]["eps0_growth_free_outside_w_probes"] = ["0/1", "1/4", "4/9", "3/4", "1/1"]

    # Сверка access-law при исходных массах и фиксированном остатке 1:4
    fx0 = access_panel["expected_log_ratio"]["bounds"]["upper"]["epsilon_0_percentage_points"]
    fx1 = access_panel["expected_log_ratio"]["bounds"]["upper"]["epsilon_1_percentage_points"]
    with localcontext() as ctx:
        ctx.prec = PRECISION
        fixed0 = decimal_fraction(Q(1, 5)) * log_regime_value(terms["0"], Q(0)) + decimal_fraction(Q(4, 5)) * log_regime_value(terms["2"], Q(0))
        tail_fixed0 = log_regime_value(terms["1"], Q(0))
        source0 = (1 - decimal_fraction(Q(4, 9))) * fixed0 + decimal_fraction(Q(4, 9)) * tail_fixed0
        fixed1 = decimal_fraction(Q(1, 5)) * log_regime_value(terms["0"], Q(1)) + decimal_fraction(Q(4, 5)) * log_regime_value(terms["2"], Q(1))
        tail_fixed1 = log_regime_value(terms["1"], Q(1))
        source1 = (1 - decimal_fraction(Q(4, 9))) * fixed1 + decimal_fraction(Q(4, 9)) * tail_fixed1
        for epsilon in PROBES:
            ratio = decimal_fraction(epsilon)
            direct = (1 - ratio) * source0 + ratio * source1
            calculated = (1 - decimal_fraction(Q(4, 9))) * (
                decimal_fraction(Q(1, 5)) * log_regime_value(terms["0"], epsilon)
                + decimal_fraction(Q(4, 5)) * log_regime_value(terms["2"], epsilon)
            ) + decimal_fraction(Q(4, 9)) * log_regime_value(terms["1"], epsilon)
            if abs(direct - calculated) > RADIUS:
                raise ValueError(f"w=4/9 fixed 1:4 log check failed at epsilon={epsilon}")
            if abs(source0 - Decimal(str(fx0)) / 100) > RADIUS or abs(source1 - Decimal(str(fx1)) / 100) > RADIUS:
                raise ValueError("w=4/9 fixed 1:4 log check differs from access-law result")
    out["checks"]["access_law_at_w_4_9_outside_1_to_4_epsilon_probes"] = [fraction_text(e) for e in PROBES]
    out["checks"]["eps0_growth_log"] = "passed"

    # Все U_j не убывают по eps; при eps=0 уже доказано w* больше 5%
    if terms["0"]["diagonal_log"] <= 0 or terms["1"]["diagonal_log"] >= 0:
        raise ValueError("Log boundary needs positive outside and negative worst-regime terms")
    for r in REGIMES:
        if terms[r]["uses_tv"] and terms[r]["off_diagonal_log"] < terms[r]["diagonal_log"]:
            raise ValueError("TV optimizer must have a nonnegative log slope")
    if log_regime_value(terms["1"], Q(1)) >= 0:
        raise ValueError("Worst-regime upper log must remain negative")
    _, _, outside0, tail0, boundary0 = log_at_epsilon(terms, Q(0))
    if boundary0 <= Decimal("0.05"):
        raise ValueError("Log growth threshold does not exceed the 5% tail mass")
    with localcontext() as ctx:
        ctx.prec = PRECISION
        at_5 = outside0 * Decimal(19) / Decimal(20) + tail0 / Decimal(20)
    at_5_enclosure = signed_enclosure(at_5)
    if at_5_enclosure[0] <= 0:
        raise ValueError("Cannot certify positive upper log effect at w=5% and eps=0")
    out["checks"]["boundary_monotone_in_epsilon"] = True
    out["checks"]["minimum_boundary_at_epsilon_0_decimal"] = str(boundary0)
    out["checks"]["upper_log_at_w_5_percent_eps0_unscaled"] = str(at_5)
    out["checks"]["upper_log_at_w_5_percent_eps0_enclosure"] = [str(x) for x in at_5_enclosure]
    out["checks"]["minimum_boundary_exceeds_5_percent"] = True
    return out


def compare_growth_thresholds(name, nav, expected_log):
    capital_scale = 90_000
    regimes = REGIMES if name != "series_R26" else ("0", "1")
    gaps = {}
    outside_lines = {}
    for key in ("0/1", "1/1"):
        nav_values = {j: Q(v) for j, v in nav["epsilon_probes"][key]["regime_upper_usd"].items()}
        log_values = expected_log["epsilon_probes"][key]["regime_upper_unscaled_log"]
        log_intervals = {j: tuple(map(Q, signed_enclosure(Decimal(v)))) for j, v in log_values.items()}
        if name == "series_R26" and (
            nav_values["0"] <= nav_values["2"] or log_intervals["0"][0] <= log_intervals["2"][1]
        ):
            raise ValueError(f"Regime 0 must dominate the other outside regime at both endpoints: {key}")
        differences = {j: nav_values[j] - capital_scale * log_intervals[j][1] for j in regimes}
        if min(differences.values()) <= 0:
            raise ValueError(f"Cannot certify a stronger NAV threshold: {name}, {key}")
        gaps[key] = {j: fraction_text(gap) for j, gap in differences.items()}
        outside_lines[key] = {j: (5 * nav_values[j] + 4 * nav_values["1"]) / 9 for j in ("0", "2")}

    roots = []
    for regime in ("0", "2"):
        start = outside_lines["0/1"][regime]
        end = outside_lines["1/1"][regime]
        if start >= 0:
            raise ValueError(f"Conditional growth must be strictly worse at w=4/9 and eps=0: {name}")
        if end >= 0:
            roots.append(-start / (end - start))
    return {
        "capital_scale_for_unscaled_log_usd": capital_scale,
        "positive_regime_gap_lower_bounds_at_endpoints_usd": gaps,
        "affine_regime_terms": True,
        "series_outside_regime_0_dominates_both_metrics": name == "series_R26",
        "nav_boundary_strictly_dominates_log_boundary_on_entire_epsilon_domain": True,
        "at_w_4_9_free_outside": {
            "epsilon_root": fraction_text(min(roots)) if roots else None,
            "strict_growth_guaranteed": "eps strictly below root" if roots else "all eps in [0,1]",
            "nav_upper_by_outside_regime_at_eps_endpoints": {
                key: {j: fraction_text(v) for j, v in values.items()} for key, values in outside_lines.items()
            },
        },
    }


def calculate():
    protocol_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_raw)
    growth, access = import_and_verify_inputs(protocol)
    output = {
        "protocol_sha256": sha256(protocol_raw).hexdigest(),
        "verified_unique_books": access["verified_unique_books"],
        "epsilon_domain": "[0,1]",
        "joint_upper_envelope": "U(w,eps)=w*U_1(eps)+(1-w)*max(U_0(eps),U_2(eps)); each U_j=(1-eps)*best diagonal + eps*best off-diagonal when the latter improves, otherwise best diagonal",
        "proof": {
            "coupling": "For any two admissible marginals a maximal coupling places at least 1-eps mass on matching leaves. A linear reward is bounded by best diagonal D and best off-diagonal F. The diagonal pair alone attains D with TV=0 if F<=D. If F>D the mixture of the optimizing pairs attains (1-eps)D+eps*F with TV=eps. The regime laws are independently selectable.",
            "outside_mass": "An arbitrary split of mass 1-w between regimes 0 and 2 maximizes a linear expectation by placing all outside mass on argmax(U_0,U_2).",
            "boundary": "If O=max(U_0,U_2)>0>U_1, the sharp robust-negativity boundary is w*=O/(O-U_1); U<=0 iff w>=w*, and U<0 iff w>w*. For w<w*, the displayed maximizing witnesses give U>0, so w>w* is necessary for a strict guarantee.",
        },
        "panels": {},
        "tail_metrics": {},
        "limits": [
            "Retrospective frozen conditional 2020 books; this is not independent-market validation or a paired causal effect.",
            "Tail conclusion is conditional on the frozen support and strict loss separations verified from the 36 books.",
        ],
    }
    for name in access["panels"]:
        nav = make_nav_panel(growth["panels"][name], access["panels"][name])
        expected_log = make_log_panel(growth["panels"][name], access["panels"][name])
        output["panels"][name] = {
            "nav": nav, "expected_log": expected_log,
            "growth_threshold_comparison": compare_growth_thresholds(name, nav, expected_log),
        }
        support = access["panels"][name]["regime_1_loss_support"]
        fixed_max = Q(support["fixed_loss_range_usd"][1])
        ml_min = Q(support["ml_loss_range_usd"][0])
        if not support["cross_regime_loss_separation"]["fixed"]["strictly_separated"] or not support["cross_regime_loss_separation"]["ml"]["strictly_separated"]:
            raise ValueError(f"Regime 1 is not strictly worst for both policies in {name}")
        if ml_min <= fixed_max:
            raise ValueError(f"ML loss support is not wholly above fixed in regime 1 for {name}")
        output["tail_metrics"][name] = {
            "regime_1_mass_condition": "w > 1/20 suffices for both 5% and 1% upper tails to lie wholly in regime 1",
            "worst_regime_separated_from_regimes_0_and_2": True,
            "ml_regime_1_loss_support_usd": support["ml_loss_range_usd"],
            "fixed_regime_1_loss_support_usd": support["fixed_loss_range_usd"],
            "strict_cross_policy_gap_usd": fraction_text(ml_min - fixed_max),
            "conclusion": "For w>5%, each policy's 5% and 1% VaR and ES is determined wholly by regime 1; every ML loss atom there exceeds every fixed loss atom, so all four differences are strictly positive for every permitted conditional law.",
            "necessary_for_robust_strict_growth_guarantee": "The NAV and log upper-bound thresholds are >5% for all eps in [0,1]; below the exact threshold a maximizing witness has positive expected effect, and at equality it is zero. Thus satisfying the threshold (strictly above it for strict negativity) implies w>5%.",
            "combined_conclusion_scope": {
                "w_strictly_above_exact_growth_boundary": "Strict negative upper bounds for both growth metrics and strict deterioration of all four tail metrics",
                "1/20_lt_w_at_or_below_growth_boundary": "Strict deterioration of all four tail metrics remains guaranteed, but strict negative growth is not guaranteed",
                "w_at_or_below_1_20": "Mass alone does not guarantee all four strict differences. At w=1/20, ES95 uses regime 1 only while VaR95 can select an outside atom.",
            },
        }
    return output


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = (json.dumps(calculate(), ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    target = HERE / "result.json"
    if args.check:
        if target.read_bytes() != rendered:
            raise SystemExit("result.json differs")
        print("joint_market_access_sensitivity result.json: OK")
    else:
        target.write_bytes(rendered)
        print("joint_market_access_sensitivity result.json: written")


if __name__ == "__main__":
    main()
