"""Independent finite-polytope check of the conditional access-law sensitivity."""
import gzip
import json
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from itertools import product
from math import prod
from pathlib import Path


HERE = Path(__file__).resolve().parent
LEAVES = ("published", "family_0", "family_1")
MASSES = (1, 4, 4)
COMPONENTS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
ARMS = ("relative_ml_joint", "relative_fixed_blend")


def dec(q):
    return D(q.numerator) / D(q.denominator)


def ledgers(protocol):
    books = {}
    calendars = set()
    for path, digest in protocol["book_sha256_relative_to_s09_root"].items():
        raw = (HERE.parent / path).read_bytes()
        assert sha256(raw).hexdigest() == digest
        book = json.loads(gzip.decompress(raw))
        ledger = book["ledger"]
        daily = ledger["daily_common"]
        dates = tuple(day["date"] for day in daily)
        assert tuple(sorted(set(dates))) == dates
        assert (len(dates), dates[0], dates[-1]) == (253, "2019-12-31", "2020-12-30")
        assert ledger["last_mark"] == dates[-1] and ledger["reconciled_marks"] == len(dates)
        assert book["status"] == "complete" and Q(daily[0]["nav_usd"]) == 100000
        calendars.add(dates)
        nav = sum(Q(daily[-1][item]) for item in COMPONENTS)
        assert nav > 0 and nav == Q(daily[-1]["nav_usd"]) == 100000 - Q(book["terminal_loss_usd"])
        access = book.get("access", book.get("variant"))
        key = (book["regime"], access, book["forecast"])
        assert key not in books
        books[key] = nav
    assert len(books) == 36 and len(calendars) == 1
    return books


def supports(books, name, regime):
    family = ("series_0", "series_1") if name == "series_R26" else ("separated_0", name.removeprefix("separated_"))
    support = ("published", *family)
    return [{leaf: books[str(regime), access, arm] for leaf, access in zip(LEAVES, support, strict=True)} for arm in ARMS]


def vertices(e):
    # Вершины симплекса совместных законов после отсечения одной полуплоскостью
    diag = [(i, i) for i in LEAVES]
    off = [(i, j) for i, j in product(LEAVES, repeat=2) if i != j]
    for pair in diag:
        yield ((Q(1), pair),)
    for left, right in product(diag, off):
        yield ((1 - e, left), (e, right))


def value(plan, rewards, logarithmic):
    return sum((dec(weight) if logarithmic else weight) * rewards[i, j] for weight, (i, j) in plan)


def pair_rewards(arms, logarithmic):
    ml, fixed = arms
    if logarithmic:
        return {(i, j): dec(ml[i]).ln() - dec(fixed[j]).ln() for i, j in product(LEAVES, repeat=2)}
    return {(i, j): ml[i] - fixed[j] for i, j in product(LEAVES, repeat=2)}


def verify_point(arms, rewards, e, spec, endpoint, logarithmic, witnesses):
    choose = min if endpoint == "lower" else max
    total = D(0) if logarithmic else Q(0)
    ratios = []
    for r, mass in enumerate(MASSES):
        ml, fixed = arms[r]
        reported = spec[str(r)]
        if logarithmic:
            entry = reported[endpoint]
            diag, off = tuple(entry["diagonal"]), tuple(entry["off_diagonal"])
            uses = entry["uses_tv"]
        else:
            side = "min" if endpoint == "lower" else "max"
            diag = tuple(reported["diagonal_" + side]["pair"])
            off = tuple(reported["off_diagonal_" + side]["pair"])
            uses = reported[endpoint + "_uses_tv"]

        for is_diag, pair in ((True, diag), (False, off)):
            exact = {(i, j): ml[i] / fixed[j] if logarithmic else ml[i] - fixed[j]
                     for i, j in product(LEAVES, repeat=2) if (i == j) == is_diag}
            recorded = (entry["diagonal_ratio_exact" if is_diag else "off_diagonal_ratio_exact"] if logarithmic
                        else reported[("diagonal_" if is_diag else "off_diagonal_") + side]["value_usd"])
            assert exact[pair] == choose(exact.values()) == Q(recorded)
        moved = e if uses else Q(0)
        plan = ((1 - moved, diag), (moved, off))
        ml_weights = [sum(w for w, (i, j) in plan if i == k) for k in LEAVES]
        fixed_weights = [sum(w for w, (i, j) in plan if j == k) for k in LEAVES]
        assert sum(ml_weights) == sum(fixed_weights) == 1
        assert min(ml_weights + fixed_weights) >= 0
        assert sum(abs(a - b) for a, b in zip(ml_weights, fixed_weights)) / 2 == moved <= e
        if witnesses is not None:
            witness = witnesses[str(r)]
            assert tuple(witness["diagonal_pair"]) == diag and tuple(witness["off_diagonal_pair"]) == off
            assert Q(witness["mismatch_mass"]) == moved

        sharp = choose(value(v, rewards[r], logarithmic) for v in vertices(e))
        assert sharp == value(plan, rewards[r], logarithmic)
        total += sharp * mass
        if e in (0, 1):
            i, j = off if moved else diag
            ratios.append((ml[i] / fixed[j]) ** mass)
    return total / 9, prod(ratios)


def tail(law, tail_mass):
    remaining = tail_mass
    weighted_loss = Q(0)
    for loss, probability in sorted(law, reverse=True):
        used = min(probability, remaining)
        weighted_loss += used * loss
        remaining -= used
        if remaining == 0:
            return loss, weighted_loss / tail_mass
    raise AssertionError("Incomplete probability law")


def tail_bounds(arms, report):
    intervals = []
    for arm in (0, 1):
        in_range = [100000 - v for v in arms[1][arm].values()]
        outside = [100000 - v for r in (0, 2) for v in arms[r][arm].values()]
        assert max(outside) < min(in_range)
        policy = "ml" if arm == 0 else "fixed"
        separation = report["cross_regime_loss_separation"][policy]
        assert Q(separation["max_regime_0_or_2_loss_usd"]) == max(outside)
        assert Q(separation["min_regime_1_loss_usd"]) == min(in_range) and separation["strictly_separated"]
        bounds = min(in_range), max(in_range)
        assert bounds == tuple(map(Q, report[("ml" if arm == 0 else "fixed") + "_loss_range_usd"]))
        intervals.append(bounds)
    assert Q(MASSES[1], sum(MASSES)) > Q(5, 100) > Q(1, 100)
    (ml0, ml1), (fixed0, fixed1) = intervals
    assert fixed1 < ml0 and report["supports_range_separated"]
    gap = ml0 - fixed1, ml1 - fixed0
    assert gap == tuple(map(Q, report["all_law_ml_minus_fixed_loss_bounds_usd"]))
    assert (-gap[1], -gap[0]) == tuple(map(Q, report["all_law_nav_difference_bounds_usd"]))
    for alpha in (Q(1, 20), Q(1, 100)):
        details = report["tail_metrics_tv_1"][str(alpha)]
        assert Q(details["regime_1_mass"]) == Q(4, 9) and details["regime_1_mass_exceeds_tail_probability"]
        for label in ("VaR_ML_minus_fixed", "ES_ML_minus_fixed"):
            assert tuple(map(Q, details["difference_bounds_usd_sharp_at_tv_1"][label])) == gap
        for index, edge in enumerate(("lower", "upper")):
            witness = details[edge + "_witness_atoms"]
            achieved = []
            for arm, policy in enumerate(("ml", "fixed")):
                # Для свидетеля можно выбрать любой лист вне хвостового режима
                leaves = ["published", witness[policy + "_regime_1_access"], "published"]
                law = [(100000 - arms[r][arm][leaf], Q(MASSES[r], 9)) for r, leaf in enumerate(leaves)]
                achieved.append(tail(law, alpha))
            assert tuple(ml - fx for ml, fx in zip(*achieved)) == (gap[index], gap[index])
    return gap


def run():
    protocol_bytes = (HERE / "protocol.json").read_bytes()
    result_bytes = (HERE / "result.json").read_bytes()
    protocol = json.loads(protocol_bytes)
    report = json.loads(result_bytes)
    assert sha256(protocol_bytes).hexdigest() == report["protocol_sha256"]
    assert tuple(Q(protocol["regime_masses"][str(i)]) for i in range(3)) == tuple(Q(x, 9) for x in MASSES)
    books = ledgers(protocol)
    assert report["verified_unique_books"] == len(books)
    names = {"series_R26", "separated_price_only", "separated_price_and_dividend"}
    assert set(report["panels"]) == names
    print("verified_books 36 identical_calendars 1 marks 253 first 2019-12-31 last 2020-12-30 initial_usd 100000")
    for name in sorted(names):
        panel = report["panels"][name]
        arms = [supports(books, name, r) for r in range(3)]
        gap = tail_bounds(arms, panel["regime_1_loss_support"])
        for logarithmic in (False, True):
            metric = panel["expected_log_ratio" if logarithmic else "nav"]
            rewards = [pair_rewards(a, logarithmic) for a in arms]
            for endpoint in ("lower", "upper"):
                bound = metric["bounds"][endpoint]
                units = "percentage_points" if logarithmic else "usd"
                read = D if logarithmic else Q
                b0, b1 = (read(bound[f"epsilon_{k}_{units}"]) for k in (0, 1))
                if endpoint == "lower":
                    assert b1 <= b0
                else:
                    assert b0 <= b1
                root = metric["zero_thresholds"][endpoint]
                assert (root is not None) == (min(b0, b1) <= 0 <= max(b0, b1))
                probes = {Q(0), Q(1, 7), Q(1, 2), Q(7, 8), Q(1)}
                if root:
                    threshold = Q(root["epsilon_exact"])
                    assert threshold == -b0 / (b1 - b0)
                    probes.update((threshold - Q(1, 10**8), threshold, threshold + Q(1, 10**8)))
                for e in sorted(probes):
                    witness = bound[f"witness_at_{e}"] if e in (0, 1) else None
                    if root and e == threshold:
                        witness = root["witness"]
                    actual, ratio_product = verify_point(arms, rewards, e, metric["regime_pair_extrema"],
                                                         endpoint, logarithmic, witness)
                    if logarithmic:
                        wanted = b0 + dec(e) * (b1 - b0)
                        assert abs(100 * actual - wanted) < D("1e-70")
                        if e in (0, 1):
                            assert ratio_product < 1 and actual < 0
                            check = metric["sign_checks"][f"{endpoint}_epsilon_{e}"]
                            assert check["sign"] == "negative"
                            lo, hi = map(D, check["enclosure_unscaled"])
                            assert lo < actual < hi < 0, (name, endpoint, str(e), lo, actual, hi)
                            assert (hi - lo) == D("2e-100")
                            assert lo < D(check["unscaled_log_expectation"]) < hi
                    else:
                        assert actual == b0 + e * (b1 - b0)
                        if root and e == threshold:
                            assert actual == 0
                print(name, "E_log_pp" if logarithmic else "E_NAV_USD", endpoint,
                      "eps0", f"{float(b0):.10f}", "eps1", f"{float(b1):.10f}",
                      "root", root["epsilon_exact"] if root else "none", "probes", len(probes))
        print(name, "VaR95_VaR99_ES95_ES99_delta_USD_all_laws", *map(str, gap))
    print("endpoint_log_signs 12 exact_via_rational_product enclosures_checked_at_precision 125")
    print("joint_polytope_vertices_per_interior_epsilon 3_diagonal_plus_18_diagonal_mismatch_mixtures")
    print("protocol_sha256", report["protocol_sha256"])
    print("result_sha256", sha256(result_bytes).hexdigest())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification")
    with localcontext() as ctx:
        ctx.prec = 125
        run()
