"""Independently verify the S09 expectation bounds from saved account ledgers."""

from decimal import Decimal, localcontext
from fractions import Fraction
from gzip import decompress
from hashlib import sha256
from itertools import product
from json import loads
from math import lcm, prod
from pathlib import Path


HERE = Path(__file__).resolve().parent
S09 = HERE.parent
REGIMES = ("0", "1", "2")
MASSES = tuple(map(Fraction, ("1/9", "4/9", "4/9")))
MIXTURE = tuple(map(Fraction, ("1/2", "1/4", "1/4")))
PANELS = (
    ("series_R26", "series", None),
    ("separated_price_only", "separated", "price_only"),
    ("separated_price_and_dividend", "separated", "price_and_dividend"),
)
FORECASTS = ("relative_fixed_blend", "relative_ml_joint")
COMPONENTS = (
    "settled_cash_usd",
    "unsettled_sales_usd",
    "dividend_receivables_usd",
    "marked_positions_usd",
)


def checked_bytes(path, digest):
    raw = (S09 / path).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"SHA-256 differs for {path}")
    return raw


def path_for(regime, access, forecast, variant):
    if access == "separated_1":
        return f"hp_carry_sensitivity/checkpoints/regime_{regime}-{forecast}-{variant}.json.gz"
    return f"annual_forecast_pair/checkpoints_certified/regime_{regime}-{access}-{forecast}.json.gz"


def ledger_nav(path, digest, regime, access, forecast, variant):
    book = loads(decompress(checked_bytes(path, digest)))
    assert (book["regime"], book["forecast"], book["status"]) == (regime, forecast, "complete"), path
    if access == "separated_1":
        assert book["variant"] == variant, path
    else:
        assert book["access"] == access, path
    ledger = book["ledger"]
    marks = ledger["daily_common"]
    assert len(marks) == ledger["reconciled_marks"] == 253, path
    last = marks[-1]
    assert last["date"] == ledger["last_mark"] == "2020-12-30", path
    nav = sum(Fraction(last[component]) for component in COMPONENTS)
    assert nav > 0, path
    assert nav == Fraction(last["nav_usd"]) == Fraction(ledger["nav_on_common_last_mark_usd"]), path
    assert nav == 100000 - Fraction(book["terminal_loss_usd"]), path
    return nav


def outcomes(fixed, candidate, law):
    denominator = lcm(*(weight.denominator for weight in law.values()))
    expected_difference = sum(weight * (candidate[key] - fixed[key]) for key, weight in law.items())
    ratio_power = prod((candidate[key] / fixed[key]) ** int(weight * denominator)
                       for key, weight in law.items())
    return expected_difference, ratio_power, denominator


def verify_log(ratio_power, denominator, recorded_sign, recorded_points):
    exact_sign = "positive" if ratio_power > 1 else "negative" if ratio_power < 1 else "zero"
    assert exact_sign == recorded_sign == "negative"
    with localcontext() as context:
        context.prec = 80
        ratio = Decimal(ratio_power.numerator) / Decimal(ratio_power.denominator)
        points = 100 * ratio.ln() / denominator
        assert abs(points - Decimal(recorded_points)) < Decimal("1e-48")


def tail(values, law, alpha):
    losses = sorted((100000 - values[key], weight) for key, weight in law.items() if weight)
    running = Fraction(0)
    for var, weight in losses:
        running += weight
        if running >= 1 - alpha:
            break
    area, remaining = Fraction(0), alpha
    for loss, weight in reversed(losses):
        used = min(remaining, weight)
        area += used * loss
        remaining -= used
        if remaining == 0:
            return var, area / alpha
    raise ValueError("Law has insufficient mass")


def verify_panel(panel, prior, source, nav_cache, family, variant):
    leaves = ("published", f"{family}_0", f"{family}_1")
    cases = tuple(product(REGIMES, leaves))
    arms = []
    for forecast in FORECASTS:
        arm = {}
        for regime, access in cases:
            path = path_for(regime, access, forecast, variant)
            if path not in nav_cache:
                nav_cache[path] = ledger_nav(path, source[path], regime, access, forecast, variant)
            arm[regime, access] = nav_cache[path]
        arms.append(arm)
    fixed, candidate = arms
    published_leaves = {(row["regime"], row["access"]): row for row in panel["leaf_values"]}
    assert len(panel["leaf_values"]) == len(published_leaves) == len(cases)
    for key in cases:
        row = published_leaves[key]
        assert Fraction(row["fixed_nav_usd"]) == fixed[key]
        assert Fraction(row["ml_nav_usd"]) == candidate[key]
        assert Fraction(row["ml_minus_fixed_nav_usd"]) == candidate[key] - fixed[key]
        assert Fraction(row["ml_over_fixed_nav_ratio"]) == candidate[key] / fixed[key]

    vertices = {}
    for chosen in product(leaves, repeat=3):
        law = dict(zip(zip(REGIMES, chosen), MASSES))
        vertices[chosen] = outcomes(fixed, candidate, law)
    actual_vertices = {}
    for row in panel["all_27_vertices"]:
        chosen = tuple(row["access_by_regime"][regime] for regime in REGIMES)
        assert chosen not in actual_vertices
        actual_vertices[chosen] = row
    assert set(actual_vertices) == set(vertices) and len(vertices) == 27
    for chosen, (difference, ratio_power, denominator) in vertices.items():
        row = actual_vertices[chosen]
        assert denominator == 9 and difference == Fraction(row["expected_nav_difference_usd"]) < 0
        assert ratio_power == Fraction(row["log_product_exact"])
        verify_log(ratio_power, denominator, row["log_sign_exact"], row["expected_log_ratio_percentage_points"])

    nav_bounds = panel["expected_nav_difference_bounds_usd"]
    log_bounds = panel["expected_log_ratio_bounds"]
    for end, extreme in (("lower", min), ("upper", max)):
        nav_witness = tuple(nav_bounds[f"{end}_witness_access_by_regime"][r] for r in REGIMES)
        log_witness = tuple(log_bounds[f"{end}_witness_access_by_regime"][r] for r in REGIMES)
        assert Fraction(nav_bounds[end]) == vertices[nav_witness][0] == extreme(v[0] for v in vertices.values())
        ratio_power = Fraction(log_bounds[f"{end}_product_exact"])
        assert ratio_power == vertices[log_witness][1] == extreme(v[1] for v in vertices.values())
        verify_log(ratio_power, 9, log_bounds[f"{end}_sign_exact"], log_bounds[f"{end}_percentage_points"])

    mixture = {(r, a): mass * weight for r, mass in zip(REGIMES, MASSES)
               for a, weight in zip(leaves, MIXTURE)}
    difference, ratio_power, denominator = outcomes(fixed, candidate, mixture)
    original = panel["original_mixture_1_2_1_4_1_4"]
    assert denominator == 36 and difference == Fraction(original["expected_nav_difference_usd"]) < 0
    assert ratio_power == Fraction(original["expected_log_product_exact_denominator_36"])
    verify_log(ratio_power, denominator, original["expected_log_sign_exact"], original["expected_log_percentage_points"])

    for arm in arms:
        assert max(arm["1", a] for a in leaves) < min(arm[r, a] for r in ("0", "2") for a in leaves)
    tail_delta = {a: fixed["1", a] - candidate["1", a] for a in leaves}
    tail_range = [min(tail_delta.values()), max(tail_delta.values())]
    assert tail_range[0] > 0
    assert tail_range == list(map(Fraction, prior["difference_bounds_usd"]))
    assert tail_range == list(map(Fraction, panel["previous_confirmed_paired_var_es_loss_difference_usd"]))
    for alpha in (Fraction(1, 20), Fraction(1, 100)):
        assert alpha < MASSES[1]
        for extreme in (min, max):
            chosen = extreme(leaves, key=tail_delta.get)
            law = {("0", "published"): MASSES[0], ("1", chosen): MASSES[1],
                   ("2", "published"): MASSES[2]}
            gaps = tuple(b - a for a, b in zip(tail(fixed, law, alpha), tail(candidate, law, alpha)))
            assert gaps == (tail_delta[chosen],) * 2
        for forecast, arm in zip(FORECASTS, arms):
            published = prior["reference_tail"][str(1 - alpha)][forecast]
            assert tail(arm, mixture, alpha) == tuple(Fraction(published[key]) for key in ("VaR", "ES"))


def main():
    if not __debug__:
        raise SystemExit("Run without -O to retain arithmetic checks")
    protocol_raw = (HERE / "protocol.json").read_bytes()
    protocol = loads(protocol_raw)
    result = loads((HERE / "result.json").read_bytes())
    assert result["protocol_sha256"] == sha256(protocol_raw).hexdigest()
    sources = protocol["source_sha256_relative_to_s09_root"]
    for path, digest in sources.items():
        checked_bytes(path, digest)
    prior_file = "forecast_tail_robustness/result.json"
    prior = loads(checked_bytes(prior_file, sources[prior_file]))["comparisons"]
    assert tuple(protocol["fixed_regime_weights"]) == REGIMES
    assert tuple(map(Fraction, protocol["fixed_regime_weights"].values())) == MASSES
    assert tuple(protocol["original_within_regime_mixture"]) == ("published", "family_0", "family_1")
    assert tuple(map(Fraction, protocol["original_within_regime_mixture"].values())) == MIXTURE
    assert set(result["panels"]) == {name for name, _, _ in PANELS}
    source = protocol["book_sha256_relative_to_s09_root"]
    nav_cache = {}
    for name, family, variant in PANELS:
        verify_panel(result["panels"][name], prior[name], source, nav_cache, family, variant)
    assert len(nav_cache) == result["verified_unique_books"] == 36 and set(nav_cache) == set(source)
    assert result["panel_vertex_count"] == 27 and result["total_vertex_count"] == 81
    print("Independent S09 check passed: 36 ledgers, 81 vertices, 12 bounds and witnesses, "
          "6 original-mixture metrics, 24 VaR/ES tail checks.")


if __name__ == "__main__":
    main()
