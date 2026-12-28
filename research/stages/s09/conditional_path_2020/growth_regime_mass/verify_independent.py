"""Reconstruct the paired growth and tail bounds directly from 36 frozen ledgers."""

from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from gzip import decompress
from hashlib import sha256
from itertools import product
from json import loads
from math import lcm, prod
from pathlib import Path


HERE = Path(__file__).resolve().parent
S09 = HERE.parent
COMPONENTS = ("settled_cash_usd", "unsettled_sales_usd", "marked_positions_usd", "dividend_receivables_usd")
PANELS = (
    ("series_R26", "series", None),
    ("separated_price_only", "separated", "price_only"),
    ("separated_price_and_dividend", "separated", "price_and_dividend"),
)
FORECASTS = ("relative_fixed_blend", "relative_ml_joint")
TOLERANCE = D("1e-57")


def decimal(number):
    return D(number.numerator) / D(number.denominator)


def load_books():
    protocol = loads((S09 / "forecast_growth_robustness/protocol.json").read_text())
    books = {}
    for filename, digest in protocol["book_sha256_relative_to_s09_root"].items():
        raw = (S09 / filename).read_bytes()
        assert sha256(raw).hexdigest() == digest, filename
        book = loads(decompress(raw))
        ledger = book["ledger"]
        marks = ledger["daily_common"]
        assert book["status"] == "complete" and len(marks) == ledger["reconciled_marks"] == 253
        assert marks[-1]["date"] == ledger["last_mark"] == "2020-12-30"
        nav = sum(Q(marks[-1][field]) for field in COMPONENTS)
        assert nav > 0 and nav == Q(marks[-1]["nav_usd"]) == 100000 - Q(book["terminal_loss_usd"])
        access = book.get("access")
        variant = book.get("variant")
        if filename.startswith("hp_carry_sensitivity/"):
            access = "separated_1"
            assert variant in {"price_only", "price_and_dividend"}
        else:
            assert variant is None
        key = (book["regime"], access, variant, book["forecast"])
        assert key not in books, key
        books[key] = nav
    assert len(books) == 36
    return books


def supports(leaves, fixed):
    for tail in leaves:
        if fixed:
            for a, b in product(leaves, repeat=2):
                yield tail, (("0", a, Q(1, 5)), ("2", b, Q(4, 5)))
        else:
            for group, leaf in product(("0", "2"), leaves):
                yield tail, ((group, leaf, Q(1)),)


def weights(support, mass):
    tail, outer = support
    return [(("1", tail), mass)] + [((group, leaf), (1 - mass) * share) for group, leaf, share in outer]


def value(support, mass, scores):
    return sum(weight * scores[key] if isinstance(scores[key], Q) else decimal(weight) * scores[key]
               for key, weight in weights(support, mass))


def signed_log_product(support, mass, ratios):
    terms = weights(support, mass)
    denom = lcm(*(w.denominator for _, w in terms))
    return prod(ratios[key] ** int(w * denom) for key, w in terms)


def close(x, y, metric):
    if metric == "nav":
        assert x == Q(y), (x, y)
    else:
        assert abs(x - D(y)) < TOLERANCE, (x, y)


def check_bound(row, scores, nav, ratios, domain, metric, extrema):
    witness = row["witness"]
    outside = tuple((group, access, Q(witness["outside_conditional_weights"][group]))
                    for group, access in witness["outside_access"].items())
    assert sum(x[2] for x in outside) == 1
    support = (witness["tail_access"], outside)
    assert support in domain
    weights_by_group = {k: Q(v) for k, v in witness["outside_conditional_weights"].items()}
    assert set(weights_by_group) == {"0", "2"} and sum(weights_by_group.values()) == 1
    assert {k for k, val in weights_by_group.items() if val} == set(witness["outside_access"])
    assert Q(witness["outside_nav"]) == value(support, Q(0), nav)
    assert Q(witness["tail_nav"]) == value(support, Q(1), nav)
    denominator = lcm(*(share.denominator for _, _, share in outside))
    assert denominator == witness["outside_log_denominator"]
    assert Q(witness["outside_log_basis"]) == signed_log_product(support, Q(0), ratios)
    assert Q(witness["tail_log_basis"]) == ratios["1", support[0]]
    for mass in (Q(0), Q(1), Q(4, 9), Q(1, 100), Q(1, 20), Q(3, 5)):
        sharp = extrema(value(vertex, mass, scores) for vertex in domain)
        close(value(support, mass, scores), sharp, metric)
        if mass in {0, 1, Q(4, 9)}:
            tag = {0: "0", 1: "1", Q(4, 9): "4_9"}[mass]
            close(sharp, row["at_w_" + tag], metric)
    left, right = (value(support, q, scores) for q in (Q(0), Q(1)))
    assert right < 0
    if left < 0:
        assert row["zero_crossing"] is None and row["strict_negative_range"] == "all"
        return
    root = left / (left - right)
    close(root, row["zero_crossing"], metric)
    assert row["strict_negative_range"] == "strictly_above_zero_crossing"
    if metric == "nav":
        assert value(support, root, scores) == 0
        assert value(support, root - Q(1, 10**12), scores) > 0 > value(support, root + Q(1, 10**12), scores)
    else:
        lo, hi = map(Q, row["rational_sign_bracket"])
        assert decimal(lo) < root < decimal(hi)
        assert signed_log_product(support, lo, ratios) > 1 > signed_log_product(support, hi, ratios)
        assert abs((1 - root) * left + root * right) < D("1e-75")


def tails(arm, w, tail, other, alpha):
    # Both arms have strictly separated losses between the tail and outside regimes.
    losses = sorted((100000 - arm[key], mass) for key, mass in ((tail, w), (other, 1 - w)) if mass)
    cdf = Q(0)
    for var, mass in losses:
        cdf += mass
        if cdf >= 1 - alpha:
            break
    rest, area = alpha, Q(0)
    for loss, mass in reversed(losses):
        used = min(rest, mass)
        area += used * loss
        rest -= used
    assert rest == 0
    return var, area / alpha


def check_tail(joint, arms, nav):
    inner = [key for key in nav if key[0] == "1"]
    outer = [key for key in nav if key[0] != "1"]
    assert all(max(arm[key] for key in inner) < min(arm[key] for key in outer) for arm in arms)
    d1 = -max(nav[key] for key in inner)
    d0 = -max(nav[key] for key in outer)
    root = -d0 / (d1 - d0)
    assert d0 < 0 < d1 and Q(joint["strict_joint_deterioration_above_w"]) == root
    for level, row in joint["tail_conditions"].items():
        alpha = 1 - Q(level)
        es_root = alpha * root
        assert Q(row["strict_positive_var_above"]) == alpha and Q(row["strict_positive_es_above"]) == es_root
        assert Q(row["min_var_difference_at_alpha_usd"]) == d0
        for w in (alpha - Q(1, 10**7), alpha, alpha + Q(1, 10**7), es_root, root, Q(4, 9)):
            differences = []
            for tail, other in product(inner, outer):
                fixed, ml = (tails(arm, w, tail, other, alpha) for arm in arms)
                differences.append(tuple(c - f for f, c in zip(fixed, ml)))
            assert min(pair[0] for pair in differences) == (d1 if w > alpha else d0)
            assert min(pair[1] for pair in differences) == (d1 if w >= alpha else (w*d1 + (alpha-w)*d0)/alpha)


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    raw = (HERE / "protocol.json").read_bytes()
    protocol = loads(raw)
    result = loads((HERE / "result.json").read_text())
    assert result["protocol_sha256"] == sha256(raw).hexdigest()
    for name, digest in protocol["input_sha256"].items():
        assert sha256((S09 / name).read_bytes()).hexdigest() == digest
    books = load_books()
    with localcontext() as precision:
        precision.prec = 85
        for name, family, variant in PANELS:
            leaves = ("published", family+"_0", family+"_1")
            keys = tuple(product(("0", "1", "2"), leaves))
            arms = [
                {key: books[*key, variant if key[1]=="separated_1" else None, forecast] for key in keys}
                for forecast in FORECASTS
            ]
            nav = {key: arms[1][key] - arms[0][key] for key in keys}
            ratios = {key: arms[1][key] / arms[0][key] for key in keys}
            logs = {key: 100 * decimal(ratios[key]).ln() for key in keys}
            assert set(result["panels"][name]) == {"fixed_outside_ratio", "free_outside_ratio"}
            for law, panel in result["panels"][name].items():
                assert law in {"fixed_outside_ratio", "free_outside_ratio"}
                domain = tuple(supports(leaves, law == "fixed_outside_ratio"))
                for metric, scores in (("nav", nav), ("log", logs)):
                    for label, extrema in (("lower", min), ("upper", max)):
                        check_bound(panel[metric][label], scores, nav, ratios, domain, metric, extrema)
            check_tail(result["free_outside_ratio_joint_comparison"][name], arms, nav)
    print("PASS: 36 ledgers, 135 shared-law vertices, 24 affine bounds and witnesses, 10 strict roots, "
          "648 direct two-leaf VaR/ES pairs across three panels; VaR < 0 < ES at w = alpha (sharp minima).")


if __name__ == "__main__":
    main()
