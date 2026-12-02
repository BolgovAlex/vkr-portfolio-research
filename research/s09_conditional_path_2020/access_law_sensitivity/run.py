"""Точные TV-границы ожиданий по замороженным книгам S09."""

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
SUPPORT = ("published", "family_0", "family_1")
REGIMES = ("0", "1", "2")
MASS = {"0": Q(1, 9), "1": Q(4, 9), "2": Q(4, 9)}


def load_frozen_leaf_navs(protocol):
    audit_path = S09 / "forecast_tail_robustness/audit.py"
    spec = importlib.util.spec_from_file_location("frozen_s09_audit", audit_path)
    audit = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = audit
    spec.loader.exec_module(audit)
    source_protocol = json.loads((S09 / "forecast_tail_robustness/protocol.json").read_bytes())
    panels = audit.load_inputs(source_protocol)
    verified = set()
    output = {}
    initial = Q(protocol["initial_nav_usd"])
    for panel_name, panel in panels.items():
        if panel_name == "series_R26":
            family, variant = "series", panel_name
        else:
            family, variant = "separated", panel_name.removeprefix("separated_")
        fixed_loss = audit.verify_arm(panel["arms"]["relative_fixed_blend"], "relative_fixed_blend",
                                      family, variant, source_protocol, verified)
        ml_loss = audit.verify_arm(panel["arms"]["relative_ml_joint"], "relative_ml_joint",
                                   family, variant, source_protocol, verified)
        output[panel_name] = {
            "fixed": {(regime, "published" if access == "published" else
                       "family_0" if access.endswith("_0") else "family_1"): initial - loss
                      for (regime, access), loss in fixed_loss.items()},
            "ml": {(regime, "published" if access == "published" else
                    "family_0" if access.endswith("_0") else "family_1"): initial - loss
                   for (regime, access), loss in ml_loss.items()},
        }
        expected = {(r, a) for r in REGIMES for a in SUPPORT}
        if set(output[panel_name]["fixed"]) != expected or set(output[panel_name]["ml"]) != expected:
            raise ValueError(f"Incomplete terminal NAV panel: {panel_name}")
        if any(value <= 0 for value in output[panel_name]["fixed"].values()) or any(
            value <= 0 for value in output[panel_name]["ml"].values()
        ):
            raise ValueError(f"Nonpositive terminal NAV: {panel_name}")
    if len(verified) != 36:
        raise ValueError(f"Expected 36 unique validated books, found {len(verified)}")
    return output


def decimal_log(value, precision):
    with localcontext() as ctx:
        ctx.prec = precision
        return (Decimal(value.numerator) / Decimal(value.denominator)).ln()


def decimal_fraction(value, precision):
    with localcontext() as ctx:
        ctx.prec = precision
        return Decimal(value.numerator) / Decimal(value.denominator)


def sign(value):
    return "positive" if value > 0 else "negative" if value < 0 else "zero"


def fraction_text(value):
    return f"{value.numerator}/{value.denominator}"


def verify_protocol(protocol):
    for rel, expected in protocol["source_sha256_relative_to_s09_root"].items():
        actual = sha256((S09 / rel).read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"Frozen source changed: {rel}")
    # The frozen source protocol embeds the book digests checked by audit.verify_arm.
    source_protocol = json.loads((S09 / "forecast_growth_robustness/protocol.json").read_bytes())
    if source_protocol["book_sha256_relative_to_s09_root"] != protocol["book_sha256_relative_to_s09_root"]:
        raise ValueError("36-book manifest differs from frozen source protocol")
    if protocol["regime_masses"] != {k: fraction_text(v) for k, v in MASS.items()}:
        raise ValueError("Frozen regime masses differ")


def choose_pairs(rewards, ratios=None):
    # Reward order is NAV difference for NAV, exact positive ratio order for log utility.
    order = ratios if ratios is not None else rewards
    diagonal = [(order[i], i, i) for i in SUPPORT]
    offdiag = [(order[i] / order[j] if ratios is not None else rewards[i, j], i, j)
               for i in SUPPORT for j in SUPPORT if i != j]
    dmin, dmax = min(diagonal), max(diagonal)
    omin, omax = min(offdiag), max(offdiag)
    low = dmin if omin[0] >= dmin[0] else omin
    high = dmax if omax[0] <= dmax[0] else omax
    return {
        "lower": {"diagonal": [dmin[1], dmin[2]], "off_diagonal": [omin[1], omin[2]],
                  "uses_tv": omin[0] < dmin[0]},
        "upper": {"diagonal": [dmax[1], dmax[2]], "off_diagonal": [omax[1], omax[2]],
                  "uses_tv": omax[0] > dmax[0]},
    }


def nav_bounds(nav_fixed, nav_ml):
    result = {}
    for regime in REGIMES:
        reward = {(i, j): nav_ml[regime, i] - nav_fixed[regime, j]
                  for i in SUPPORT for j in SUPPORT}
        diagonal = {i: reward[i, i] for i in SUPPORT}
        dlo, dhi = min(diagonal, key=diagonal.get), max(diagonal, key=diagonal.get)
        olo, ohi = min(((i, j) for i in SUPPORT for j in SUPPORT if i != j), key=reward.get), max(
            ((i, j) for i in SUPPORT for j in SUPPORT if i != j), key=reward.get)
        result[regime] = {
            "diagonal_min": {"value_usd": fraction_text(diagonal[dlo]), "pair": [dlo, dlo]},
            "diagonal_max": {"value_usd": fraction_text(diagonal[dhi]), "pair": [dhi, dhi]},
            "off_diagonal_min": {"value_usd": fraction_text(reward[olo]), "pair": list(olo)},
            "off_diagonal_max": {"value_usd": fraction_text(reward[ohi]), "pair": list(ohi)},
            "lower_uses_tv": reward[olo] < diagonal[dlo],
            "upper_uses_tv": reward[ohi] > diagonal[dhi],
        }
    return result


def affine_bounds(regime_pairs, endpoint, epsilon):
    total = Q(0)
    witnesses = {}
    for regime in REGIMES:
        row = regime_pairs[regime]
        if endpoint == "lower":
            diag, off = row["diagonal_min"], row["off_diagonal_min"]
            active = row["lower_uses_tv"]
        else:
            diag, off = row["diagonal_max"], row["off_diagonal_max"]
            active = row["upper_uses_tv"]
        amount = epsilon if active else Q(0)
        value = (1 - amount) * Q(diag["value_usd"]) + amount * Q(off["value_usd"])
        total += MASS[regime] * value
        witnesses[regime] = {
            "diagonal_pair": diag["pair"], "off_diagonal_pair": off["pair"],
            "mismatch_mass": fraction_text(amount),
        }
    return total, witnesses


def root_fraction(regime_pairs, endpoint):
    at_zero, _ = affine_bounds(regime_pairs, endpoint, Q(0))
    at_one, _ = affine_bounds(regime_pairs, endpoint, Q(1))
    if at_zero == 0:
        return Q(0)
    if at_one == 0:
        return Q(1)
    if at_zero * at_one > 0:
        return None
    return at_zero / (at_zero - at_one)


def log_setup(nav_fixed, nav_ml, regime_pairs, precision):
    pairs = {}
    ratios = {}
    for regime in REGIMES:
        ratios[regime] = {i: nav_ml[regime, i] / nav_fixed[regime, i] for i in SUPPORT}
        pairs[regime] = {}
        for endpoint in ("lower", "upper"):
            spec = regime_pairs[regime][endpoint]
            pairs[regime][endpoint] = {
                "diagonal_pair": spec["diagonal"],
                "off_diagonal_pair": spec["off_diagonal"],
                "uses_tv": spec["uses_tv"],
            }
    log_rewards = {}
    for regime in REGIMES:
        log_rewards[regime] = {}
        for i in SUPPORT:
            for j in SUPPORT:
                ratio = nav_ml[regime, i] / nav_fixed[regime, j]
                if not Q(1, 2) <= ratio <= Q(2):
                    raise ValueError(f"Cross-policy NAV ratio outside certified log sensitivity range: {regime}, {i}, {j}")
                log_rewards[regime][i, j] = decimal_log(ratio, precision)
    return ratios, pairs, log_rewards


def log_value(log_pairs, log_rewards, endpoint, epsilon, precision):
    with localcontext() as ctx:
        ctx.prec = precision
        total = Decimal(0)
        witnesses = {}
        for regime in REGIMES:
            spec = log_pairs[regime][endpoint]
            di, dj = spec["diagonal_pair"]
            oi, oj = spec["off_diagonal_pair"]
            amount = epsilon if spec["uses_tv"] else Decimal(0)
            total += decimal_fraction(MASS[regime], precision) * (
                (1 - amount) * log_rewards[regime][di, dj]
                + amount * log_rewards[regime][oi, oj]
            )
            witnesses[regime] = {"diagonal_pair": [di, dj], "off_diagonal_pair": [oi, oj],
                                 "mismatch_mass": str(+amount)}
        return +total, witnesses


def calculate():
    protocol_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_raw)
    verify_protocol(protocol)
    frozen = load_frozen_leaf_navs(protocol)
    precision = protocol["decimal_precision"]
    output = {"protocol_sha256": sha256(protocol_raw).hexdigest(),
              "verified_unique_books": 36, "epsilon_domain": "[0,1]",
              "coupling_interpretation": protocol["tv_definition"], "panels": {}}
    for panel, source in frozen.items():
        nav_fixed = source["fixed"]
        nav_ml = source["ml"]
        nav_regimes = nav_bounds(nav_fixed, nav_ml)
        nav_out = {"regime_pair_extrema": nav_regimes, "bounds": {}, "zero_thresholds": {}}
        for endpoint in ("lower", "upper"):
            zero, witness0 = affine_bounds(nav_regimes, endpoint, Q(0))
            one, witness1 = affine_bounds(nav_regimes, endpoint, Q(1))
            threshold = root_fraction(nav_regimes, endpoint)
            nav_out["bounds"][endpoint] = {
                "epsilon_0_usd": fraction_text(zero), "epsilon_1_usd": fraction_text(one),
                "epsilon_0_usd_decimal": str(decimal_fraction(zero, precision)),
                "epsilon_1_usd_decimal": str(decimal_fraction(one, precision)),
                "witness_at_0": witness0, "witness_at_1": witness1,
                "linear_in_epsilon": True,
            }
            nav_out["zero_thresholds"][endpoint] = None if threshold is None else {
                "epsilon_exact": fraction_text(threshold),
                "bound_crosses_from": "negative to positive" if endpoint == "upper" else "positive to negative",
                "witness": affine_bounds(nav_regimes, endpoint, threshold)[1],
            }

        log_regimes = {}
        for regime in REGIMES:
            rows = nav_regimes[regime]
            ratios_diag = {i: nav_ml[regime, i] / nav_fixed[regime, i] for i in SUPPORT}
            lowdiag, highdiag = min(SUPPORT, key=ratios_diag.get), max(SUPPORT, key=ratios_diag.get)
            off_pairs = [(i, j) for i in SUPPORT for j in SUPPORT if i != j]
            ratios_off = {(i,j):nav_ml[regime,i]/nav_fixed[regime,j] for i,j in off_pairs}
            lowoff, highoff = min(off_pairs,key=ratios_off.get), max(off_pairs,key=ratios_off.get)
            log_regimes[regime] = {
                "lower": {"diagonal": [lowdiag,lowdiag], "off_diagonal": list(lowoff),
                          "uses_tv": ratios_off[lowoff] < ratios_diag[lowdiag],
                          "diagonal_ratio_exact": fraction_text(ratios_diag[lowdiag]),
                          "off_diagonal_ratio_exact": fraction_text(ratios_off[lowoff])},
                "upper": {"diagonal": [highdiag,highdiag], "off_diagonal": list(highoff),
                          "uses_tv": ratios_off[highoff] > ratios_diag[highdiag],
                          "diagonal_ratio_exact": fraction_text(ratios_diag[highdiag]),
                          "off_diagonal_ratio_exact": fraction_text(ratios_off[highoff])},
            }
        _, log_pairs, rewards = log_setup(nav_fixed, nav_ml, log_regimes, precision)
        log_out = {"scale": "100 * E[ln(NAV_ML)] - 100 * E[ln(NAV_fixed)], log percentage points",
                   "decimal_precision":precision, "rounding_enclosure":"unscaled expected natural-log value +/- 1e-100, computed at precision 115",
                   "regime_pair_extrema":log_regimes,
                   "bound_formula":"100 * sum_r mass_r * ((1-epsilon)*ln(diagonal_ratio_r)+epsilon*ln(off_diagonal_ratio_r)) when uses_tv=true; otherwise the diagonal term alone",
                   "bounds":{}, "zero_thresholds":{}}
        for endpoint in ("lower","upper"):
            vals={}
            witnesses={}
            for e in (Decimal(0),Decimal(1)):
                val,wit=log_value(log_pairs,rewards,endpoint,e,precision)
                with localcontext() as ctx:
                    ctx.prec=precision
                    vals[str(int(e))]=str(val*Decimal(100))
                witnesses[str(int(e))]=wit
            log_out["bounds"][endpoint]={"epsilon_0_percentage_points":vals["0"],"epsilon_1_percentage_points":vals["1"],
                "witness_at_0":witnesses["0"],"witness_at_1":witnesses["1"]}
            log_out["zero_thresholds"][endpoint]=None
        log_out["sign_checks"]={}
        for endpoint in ("lower","upper"):
            for e in (Decimal(0),Decimal(1)):
                val,_=log_value(log_pairs,rewards,endpoint,e,precision)
                # All Decimal endpoint construction stays at the declared precision.
                with localcontext() as ctx:
                    ctx.prec=precision
                    radius=Decimal('1e-100')
                    enclosure=(val-radius,val+radius)
                if sign(enclosure[0]) != sign(enclosure[1]):
                    raise ValueError(f"Log sign is unresolved: {panel}, {endpoint}, epsilon={e}")
                log_out["sign_checks"][f"{endpoint}_epsilon_{int(e)}"]={"sign":sign(val),"unscaled_log_expectation":str(val),
                    "enclosure_unscaled": [str(enclosure[0]),str(enclosure[1])]}
        if log_out["sign_checks"]["lower_epsilon_1"]["sign"] != "negative" or log_out["sign_checks"]["upper_epsilon_1"]["sign"] != "negative":
            raise ValueError(f"Expected negative log bounds over epsilon in [0,1]: {panel}")
        losses_by_regime={}
        for policy, navs in (("fixed",nav_fixed),("ml",nav_ml)):
            losses_by_regime[policy]={r:{a:Q(100000)-navs[r,a] for a in SUPPORT} for r in REGIMES}
        separation={}
        for policy, losses in losses_by_regime.items():
            outside=max(losses[r][a] for r in ("0","2") for a in SUPPORT)
            inside=min(losses["1"].values())
            separation[policy]={"max_regime_0_or_2_loss_usd":fraction_text(outside),
                                "min_regime_1_loss_usd":fraction_text(inside),
                                "strictly_separated":outside<inside}
            if outside>=inside:
                raise ValueError(f"Regime 1 does not dominate upper-tail losses in {panel}, {policy}")
        regime1_mass=MASS["1"]
        tail_metrics={}
        for alpha in (Q(1,20),Q(1,100)):
            if regime1_mass<=alpha:
                raise ValueError("Regime 1 mass must exceed target VaR/ES tail probability")
            ml_losses=losses_by_regime["ml"]["1"]
            fixed_losses=losses_by_regime["fixed"]["1"]
            ml_min,ml_max=min(ml_losses,key=ml_losses.get),max(ml_losses,key=ml_losses.get)
            fx_min,fx_max=min(fixed_losses,key=fixed_losses.get),max(fixed_losses,key=fixed_losses.get)
            low=ml_losses[ml_min]-fixed_losses[fx_max]
            high=ml_losses[ml_max]-fixed_losses[fx_min]
            tail_metrics[fraction_text(alpha)]={
                "regime_1_mass":fraction_text(regime1_mass),
                "regime_1_mass_exceeds_tail_probability":True,
                "difference_bounds_usd_sharp_at_tv_1":{"VaR_ML_minus_fixed":[fraction_text(low),fraction_text(high)],
                                                         "ES_ML_minus_fixed":[fraction_text(low),fraction_text(high)]},
                "lower_witness_atoms":{"ml_regime_1_access":ml_min,"fixed_regime_1_access":fx_max},
                "upper_witness_atoms":{"ml_regime_1_access":ml_max,"fixed_regime_1_access":fx_min},
                "scope":"epsilon=1 (constraint TV<=1) only; no tightness claim for epsilon<1",
            }
        losses_f={("1",a):losses_by_regime["fixed"]["1"][a] for a in SUPPORT}
        losses_m={("1",a):losses_by_regime["ml"]["1"][a] for a in SUPPORT}
        fvals=[losses_f["1",a] for a in SUPPORT]; mvals=[losses_m["1",a] for a in SUPPORT]
        loss_cross=[m-f for m in mvals for f in fvals]
        loss_sep=(max(mvals)<min(fvals) or max(fvals)<min(mvals))
        regime1={"fixed_loss_range_usd":[fraction_text(min(fvals)),fraction_text(max(fvals))],
                 "ml_loss_range_usd":[fraction_text(min(mvals)),fraction_text(max(mvals))],
                 "supports_range_separated":loss_sep,
                 "cross_regime_loss_separation":separation,
                 "tail_metrics_tv_1":tail_metrics,
                 "all_law_ml_minus_fixed_loss_bounds_usd":[fraction_text(min(loss_cross)),fraction_text(max(loss_cross))],
                 "all_law_nav_difference_bounds_usd":[fraction_text(min(nav_ml['1',i]-nav_fixed['1',j] for i in SUPPORT for j in SUPPORT)),
                                                       fraction_text(max(nav_ml['1',i]-nav_fixed['1',j] for i in SUPPORT for j in SUPPORT))]}
        output["panels"][panel]={"nav":nav_out,"expected_log_ratio":log_out,"regime_1_loss_support":regime1}
    return output


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    result=(json.dumps(calculate(),indent=2,sort_keys=True)+"\n").encode()
    target=HERE/"result.json"
    if args.check:
        if target.read_bytes()!=result:
            raise SystemExit("result.json differs")
        print("result.json: OK")
    else:
        target.write_bytes(result)

if __name__=="__main__":
    main()
