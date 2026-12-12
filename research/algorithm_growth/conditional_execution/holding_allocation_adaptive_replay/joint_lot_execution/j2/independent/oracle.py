"""Независимый оракул малых задач и денежного контроля R5."""

import json
from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import product
from math import comb
from random import Random

CENT_FEE = Fraction(10003, 10000)
VARIANCE_EPSILON = Fraction(1, 10**15)
GAIN_EPSILON = Fraction(1, 10**9)


@dataclass(frozen=True)
class Quote:
    security_id: str
    price: int
    limit: str
    group: int
    cap: int
    reference: int


def geometry(quotes):
    indices = [
        tuple(i for i, quote in enumerate(quotes) if quote.group == group)
        for group in range(2)
    ]
    budgets = [
        sum(quotes[i].price * quotes[i].reference for i in members)
        for members in indices
    ]
    target = sum(budgets)
    slack = target // 50
    bounds = [(max(0, b - slack), min(target, b + slack)) for b in budgets]
    return indices, target, slack, bounds


def masked_gaps(q, m, values):
    moves = tuple(
        (size - match) * value for size, match, value in zip(q, m, values, strict=True)
    )
    masks = tuple(
        sum(value for i, value in enumerate(moves) if i != omitted)
        for omitted in range(-1, len(q))
    )
    mask = min(range(len(masks)), key=masks.__getitem__)
    return masks[mask], None if mask == 0 else mask - 1, masks


def variance(q, quotes, cov, total):
    weights = tuple(
        Fraction(size * row.price, total) for size, row in zip(q, quotes, strict=True)
    )
    return sum(
        weights[i] * cov[i][j] * weights[j] for i, j in product(range(len(q)), repeat=2)
    )


def reserve(q, quotes):
    return CENT_FEE * sum(
        size * Fraction(quote.limit) for size, quote in zip(q, quotes, strict=True)
    )


def choose(positive):
    if not positive:
        return None
    best = max(item[0] for item in positive)
    return min(
        (item for item in positive if best - item[0] <= GAIN_EPSILON),
        key=lambda item: (-item[1], item[2], item[3]),
    )


def direct_oracle(quotes, cash, cov, forecasts):
    groups, target, slack, bounds = geometry(quotes)
    reference = tuple(quote.reference for quote in quotes)
    totals = Counter()
    empty_packages = {role: reference for role in (*forecasts, "M", "S")}
    if not target:
        return empty_packages, {}, totals, "zero_budget"
    bucket = defaultdict(list)
    detail = {}
    for q in product(*(range(quote.cap + 1) for quote in quotes)):
        sums = [sum(q[i] * quotes[i].price for i in members) for members in groups]
        if not all(lo <= s <= hi for s, (lo, hi) in zip(sums, bounds, strict=True)):
            continue
        total = sum(sums)
        if not target - slack <= total <= target:
            continue
        totals["N"] += 1
        price = reserve(q, quotes)
        if price > cash:
            totals["cash"] += 1
            detail[q] = [total, price, None, "cash_rejected", {}]
            continue
        bucket[total, price].append(q)
    if not bucket:
        return empty_packages, detail, totals, "empty_feasible_set"
    totals["buckets"] = len(bucket)
    if reserve(reference, quotes) > cash:
        for (total, price), vectors in bucket.items():
            for q in vectors:
                detail[q] = [total, price, None, "reference_unfunded", {}]
        return empty_packages, detail, totals, "reference_unfunded"
    positive = {role: [] for role in forecasts}
    for (total, price), vectors in bucket.items():
        match = min(
            vectors,
            key=lambda q: (
                sum(
                    abs(x - s) * row.price
                    for x, s, row in zip(q, reference, quotes, strict=True)
                ),
                q,
            ),
        )
        base_variance = variance(match, quotes, cov, total)
        for q in vectors:
            stage = "control" if q == match else "variance_rejected"
            detail[q] = [total, price, match, stage, {}]
            if (
                q == match
                or base_variance - variance(q, quotes, cov, total) <= VARIANCE_EPSILON
            ):
                continue
            totals["eligible"] += 1
            scores = {
                role: masked_gaps(q, match, values)
                for role, values in forecasts.items()
            }
            detail[q] = [total, price, match, "variance_eligible", scores]
            for role, (score, _, _) in scores.items():
                if score > GAIN_EPSILON:
                    totals[f"positive_{role}"] += 1
                    positive[role].append((score, total, price, q))
    winners = {role: choose(rows) for role, rows in positive.items()}
    packs = {
        role: reference if winner is None else winner[3]
        for role, winner in winners.items()
    }
    packs["S"] = reference
    packs["M"] = detail[packs["J"]][2]
    return packs, detail, totals, "selected" if winners["J"] else "no_robust_candidate"


def productive_prefix_work(quotes):
    """Посчитать пробы по различимым префиксам уже известных листьев."""
    groups, target, _, bounds = geometry(quotes)
    counters = {"roots": [1, 1], "shifts": [], "probes": [], "leaves": []}
    for members, (lower, upper) in zip(groups, bounds, strict=True):
        names = [quotes[i] for i in members]
        caps = [range(quote.cap + 1) for quote in names]
        vet = [
            q
            for q in product(*caps)
            if lower
            <= sum(size * quote.price for size, quote in zip(q, names, strict=True))
            <= upper
        ]
        counters["leaves"].append(len(vet))
        counters["shifts"].append(
            sum(min(quote.cap, target // quote.price) + 1 for quote in names)
        )
        probes = 0
        for depth, quote in enumerate(names):
            prefixes = {leaf[:depth] for leaf in vet}
            if depth == 0:
                prefixes.add(())
            for prefix in prefixes:
                used = sum(lots * names[i].price for i, lots in enumerate(prefix))
                probes += min(quote.cap, (upper - used) // quote.price) + 1
        counters["probes"].append(probes)
    left, right = counters["leaves"]
    counters["pairs"] = left * right
    counters["W"] = (
        2 + sum(counters["shifts"]) + sum(counters["probes"]) + counters["pairs"]
    )
    return counters


def samples(seed=1937042, count=500):
    rng = Random(seed)
    for _ in range(count):
        n = rng.randint(2, 8)
        caps = [rng.randrange(3) for _ in range(n)]
        quotes = tuple(
            Quote(
                f"X{i:02}",
                rng.choice((50, 95, 98, 99, 100, 101, 102, 150)),
                rng.choice(("1.01", "1.03", "1.000007", "1.01", "1")),
                i % 2,
                cap,
                rng.randint(0, cap),
            )
            for i, cap in enumerate(caps)
        )
        cash = rng.choice(
            (
                Fraction(0),
                Fraction(2),
                Fraction(15),
                reserve(tuple(q.reference for q in quotes), quotes),
            )
        )
        # Ковариация положительно полуопределена, с внедиагональными элементами
        factor = [rng.randrange(-2, 3) for _ in range(n)]
        diagonal = [rng.randrange(0, 5) for _ in range(n)]
        cov = tuple(
            tuple(
                Fraction(factor[i] * factor[j] + (diagonal[i] if i == j else 0), 16)
                for j in range(n)
            )
            for i in range(n)
        )
        forecasts = {
            role: tuple(Fraction(rng.randrange(-8, 8), 16) for _ in range(n))
            for role in ("F", "J")
        }
        yield quotes, cash, cov, forecasts


def crafted():
    quotes = tuple(
        Quote(f"Y{i}", 100, limit, i % 2, 1, int(i < 4))
        for i, limit in enumerate(("1", "1", "1", "1", "1", "1", "1.0000003", "1"))
    )
    cov = tuple(tuple(int(i == j and i < 4) for j in range(8)) for i in range(8))
    forecasts = {
        "F": tuple(map(Fraction, (0, 0, 0, 0, "0.5", "0.25", "0.7", "0.5"))),
        "J": tuple(map(Fraction, (0, 0, 0, 0, "0.2", "0.9", "0.8", "0.2"))),
    }
    for cash in (Fraction(0), CENT_FEE * 4, Fraction(10)):
        yield quotes, cash, cov, forecasts
    expensive = tuple(
        Quote(
            row.security_id,
            row.price,
            "2" if row.reference else "1",
            row.group,
            row.cap,
            row.reference,
        )
        for row in quotes
    )
    yield expensive, Fraction(5), cov, forecasts
    # Номинал и групповой коридор проверяются на границах допуска
    price_quotes = tuple(
        Quote(f"Z{i}", price, "1.01", i % 2, 1, int(i < 2))
        for i, price in enumerate((100, 100, 96, 104, 104, 96))
    )
    cov = tuple(tuple(int(i == j and i < 2) for j in range(6)) for i in range(6))
    forecasts = {
        role: (0, 0, Fraction(1, 8), Fraction(1, 8), Fraction(1, 8), Fraction(1, 8))
        for role in ("F", "J")
    }
    yield price_quotes, Fraction(3), cov, forecasts
    one_group = tuple(
        Quote(row.security_id, row.price, row.limit, 0, row.cap, row.reference)
        for row in price_quotes
    )
    yield one_group, Fraction(3), cov, forecasts


def decimal_text(value):
    with localcontext() as ctx:
        ctx.prec = 40
        out = format(Decimal(value.numerator) / Decimal(value.denominator), "f")
    return out.rstrip("0").rstrip(".") if "." in out else out


def json_line(value):
    return (
        json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
        + "\n"
    ).encode("ascii")


def wire_small(quotes, detail):
    groups, _, _, _ = geometry(quotes)
    yield json_line(["j2-candidates-v1", [quote.security_id for quote in quotes]])
    ordered = sorted(
        detail, key=lambda q: tuple(tuple(q[i] for i in g) for g in groups)
    )
    for q in ordered:
        total, price, match, stage, _ = detail[q]
        stage = {
            "control": "matched_control",
            "variance_eligible": "variance_pass",
        }.get(stage, stage)
        yield json_line(
            [total, decimal_text(price), q, stage != "cash_rejected", match, stage]
        )


def large_oracle(journal=None):
    quotes = tuple(
        Quote(f"i{i:02}", 100, "1.01", i // 12, 1, int(i % 12 < 6)) for i in range(24)
    )
    work = productive_prefix_work(quotes)
    group_by_k = tuple(comb(6, k) ** 2 for k in range(7))
    k_counts = Counter()
    for k0, k1 in product(range(7), repeat=2):
        k_counts[k0 + k1] += group_by_k[k0] * group_by_k[k1]
    # Прямой счет всех пар, независимо от формулы кратностей
    leaves = [v for v in product((0, 1), repeat=12) if sum(v) == 6]
    direct = Counter(sum(a[6:]) + sum(b[6:]) for a, b in product(leaves, repeat=2))
    assert direct == k_counts
    groups, target, slack, _ = geometry(quotes)
    reference = tuple(quote.reference for quote in quotes)
    cash = Fraction("12.123636")
    assert reserve(reference, quotes) == cash
    assert all(len(group) == 12 for group in groups)
    probability, forced_price, gated_price = map(
        Fraction, ("51/101", "102/101", "51/101")
    )
    assert probability <= 1 and gated_price <= forced_price
    vals = {"F": Fraction("1/8"), "J": Fraction("3/32")}
    vals["H"] = vals["F"] * gated_price / forced_price
    digest = sha256()
    size = 0

    def consume(row):
        nonlocal size
        wire = json_line(row)
        digest.update(wire)
        size += len(wire)
        if journal is not None:
            journal.write(wire)

    consume(["j2-candidates-v1", [quote.security_id for quote in quotes]])
    for left, right in product(leaves, repeat=2):
        q = left + right
        # При шести покупках на группу каждый резерв равен кассе
        stage = "matched_control" if q == reference else "variance_pass"
        consume([target, decimal_text(cash), q, True, reference, stage])
    by_role = {}
    for role, one_lot in vals.items():
        for k in range(13):
            q = list(reference)
            leaving = [i for i in range(24) if reference[i]][:k]
            entering = [i for i in range(24) if not reference[i]][:k]
            for i in leaving:
                q[i] = 0
            for i in entering:
                q[i] = 1
            coeff = [one_lot if not reference[i] else 0 for i in range(24)]
            score, mask, _ = masked_gaps(q, reference, coeff)
            assert score == max(k - 1, 0) * one_lot
            assert mask == (entering[0] if entering else None)
            assert reserve(q, quotes) == cash
            assert (Fraction(k, 144) > VARIANCE_EPSILON) == (k > 0)
        by_role[role] = {
            "positive": sum(
                k_counts[k] for k in range(2, 13) if (k - 1) * one_lot > GAIN_EPSILON
            ),
            "score": str(11 * one_lot),
            "mask_index": 6,
        }
    return {
        "N": sum(k_counts.values()),
        "variance_eligible": sum(k_counts[k] for k in range(1, 13)),
        "k_counts": dict(sorted(k_counts.items())),
        "T": target,
        "allowance": slack,
        "reserve": str(Decimal(cash.numerator) / Decimal(cash.denominator)),
        "W": work,
        "roles": by_role,
        "canonical_sha256": digest.hexdigest(),
        "canonical_bytes": size,
    }


def self_check():
    """Границы строгого допуска и общей полосы, включая нецепочную ничью."""
    e = GAIN_EPSILON
    assert choose([]) is None
    tied = [(4 * e, 10, 4, (0,)), (3 * e, 11, 5, (1,)), (2 * e, 12, 5, (2,))]
    assert choose(tied) == tied[1]
    assert choose([(4 * e, 10, 4, (0,)), (3 * e - e / 100, 11, 5, (1,))]) == tied[0]
    # Общая отмена имени контроля с отрицательным денежным вкладом
    assert masked_gaps((0, 1, 1), (1, 0, 0), (3, 5, 5)) == (2, 1, (7, 10, 2, 2))
    assert masked_gaps((0, 1), (1, 0), (3, 0)) == (-3, None, (-3, 0, -3))


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--journal")
    args = cli.parse_args()
    self_check()
    if args.journal:
        with open(args.journal, "xb") as stream:
            result = large_oracle(stream)
    else:
        result = large_oracle()
    print(json.dumps(result, sort_keys=True))
