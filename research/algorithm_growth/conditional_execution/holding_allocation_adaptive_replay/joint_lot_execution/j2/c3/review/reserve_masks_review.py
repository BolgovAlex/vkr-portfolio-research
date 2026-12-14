"""Независимая сверка кассы, контролей и масок C3 по локальному комплекту."""

import argparse
import importlib
import json
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import file_digest
from math import fsum, isclose
from pathlib import Path

NATIVE = "ae6cf656d90b2990c8a684206b9348a5613bb39e574a0a32b2f49429c0f57014"
FIRST = "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44"
COMMON = "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631"
RUN = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
STAGE = (
    "research.algorithm_growth.conditional_execution."
    "holding_allocation_adaptive_replay.joint_lot_execution"
)
FILES = {
    "attempt.json",
    "result.json",
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
    "candidates.jsonl",
}


def require(predicate, label):
    if not predicate:
        raise ValueError(label)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def inspect_hashes(directory, hashes, native):
    require(set(hashes) == FILES, "external file set")
    require(hashes["first-decision.json"] == FIRST, "A3 first decision")
    require(hashes["common-book.json"] == COMMON, "A3 common book")
    require(digest(native) == NATIVE, "C1 native hash")
    for name in sorted(FILES):
        require(digest(directory / name) == hashes[name], f"external SHA of {name}")


def limits_from_signal(decision, names):
    prices = decision["signal"]["prices"]
    band = Fraction(decision["signal"]["band"])
    cents = tuple(Fraction(prices[name]) * 100 for name in names)
    require(all(price.denominator == 1 for price in cents), "nondecimal price")
    nominal = tuple(int(price) for price in cents)
    limits = tuple(int(price * (1 + band)) for price in nominal)
    reference = {
        name: (int(Decimal(lots)), Fraction(limit))
        for name, lots, limit in decision["reference"]["orders"]
        if Decimal(lots) > 0
    }
    require(len(reference) == 22, "reference support")
    require(
        all(
            Fraction(limits[i], 100) == limit
            for i, name in enumerate(names)
            if name in reference
            for _, limit in (reference[name],)
        ),
        "reference cash limit",
    )
    s = tuple(reference.get(name, (0, 0))[0] for name in names)
    unit = tuple(10003 * limit for limit in limits)
    cash = Decimal(decision["signal"]["cash"]) * 1_000_000
    require(sum(q * p for q, p in zip(s, nominal)) == 75135, "reference nominal")
    require(sum(q * r for q, r in zip(s, unit)) == 789056646, "reference reserve")
    return nominal, limits, s, unit, cash


def rows(journal, names):
    with journal.open("rb") as stream:
        require(
            json.loads(stream.readline()) == ["j2-candidates-v1", list(names)], "header"
        )
        for index, line in enumerate(stream, 1):
            t, printed, raw, funded, m, stage = json.loads(line)
            yield index, t, Decimal(printed) * 1_000_000, tuple(raw), funded, m, stage


def nominal_population(pairs, names, prices, reference):
    support = tuple(int(pairs[name]) for name in names)
    maximum = max(p * q for p, q in zip(prices, reference))
    caps = tuple(min(n, maximum // p) for n, p in zip(support, prices))
    target = sum(p * q for p, q in zip(prices, reference))
    allowance = 2 * target // 100
    order = sorted(range(len(names)), key=lambda i: (support[i] * prices[i], names[i]))
    small = set(order[: len(order) // 2])
    groups = tuple(
        tuple(i for i in range(len(names)) if (i in small) == b) for b in (True, False)
    )
    budgets = tuple(
        sum(prices[i] * reference[i] for i in members) for members in groups
    )
    populations = []
    for members, budget in zip(groups, budgets, strict=True):
        counts = {0: 1}
        upper = min(target, budget + allowance)
        for i in members:
            next_counts = Counter()
            for total, number in counts.items():
                for q in range(min(caps[i], (upper - total) // prices[i]) + 1):
                    next_counts[total + q * prices[i]] += number
            counts = next_counts
        populations.append({t: n for t, n in counts.items() if t >= budget - allowance})
    total = sum(
        u * v
        for x, u in populations[0].items()
        for y, v in populations[1].items()
        if target - allowance <= x + y <= target
    )
    return target, allowance, groups, budgets, caps, total


def forecast(frozen, decision, book, names, price, limit):
    import numpy as np
    from threadpoolctl import threadpool_limits

    review = importlib.import_module(STAGE + ".review")
    p34 = importlib.import_module(
        STAGE.rsplit(".", 1)[0] + ".limit_conditioned_execution.run"
    )
    with threadpool_limits(1), localcontext() as money:
        money.prec = 40
        archive, signal = review.load_signal(frozen, decision, book)
        universe, history, law, _, _, _, _ = archive.design_at(signal.day)
        columns = [universe.index(name) for name in names]
        history, law = history[:, columns], law[:, columns]
        start, _, eligible, _ = p34.first_block_masks(
            history,
            law,
            [Fraction(x, 100) for x in price],
            [Fraction(x, 100) for x in limit],
        )
        dividends_adjusted = (1 + law) * p34.prefix_factors(history, law, 1).mean(
            axis=0
        )
        net = dividends_adjusted - start * 1.0003
        dollars = np.array(price, dtype=float) / 100
        return (
            (net * eligible).mean(axis=0) * dollars,
            net.mean(axis=0) * dollars,
            np.cov(law, rowvar=False, ddof=1),
        )


def explicit_masks(q, m, coefficients):
    contributions = [(u - v) * float(coef) for u, v, coef in zip(q, m, coefficients)]
    uncanceled = fsum(contributions)
    values = [uncanceled] + [
        fsum(contributions[:index] + contributions[index + 1 :])
        for index in range(len(contributions))
    ]
    cancel = max(range(len(contributions)), key=contributions.__getitem__)
    expected_index = cancel if contributions[cancel] > 0 else None
    return min(values), expected_index, values


def audit(frozen, hashes, native):
    inspect_hashes(frozen, hashes, native)
    result = json.loads((frozen / "result.json").read_bytes())
    require(result["status"] == "awaiting_independent_review", "freeze status")
    require(
        result["requested_tape"]
        == result["received_tape"]
        == ["2021-06-30", "2021-07-30"],
        "freeze access boundary",
    )
    pairs = dict(json.loads(native.read_bytes()))
    names = tuple(sorted(pairs))
    require(len(names) == 27, "native support")
    submission = json.loads((frozen / "second-decision.json").read_bytes())
    book = json.loads((frozen / "common-book.json").read_bytes())
    price, limit, s, unit, cash = limits_from_signal(submission, names)
    target, allowance, groups, budgets, caps, population = nominal_population(
        pairs, names, price, s
    )
    require(population == 788352, "nominal population from multiplicities")
    journal = frozen / "candidates.jsonl"
    counts = Counter()
    best_controls = {}
    previous = None
    for index, total, amount, q, funded, _, stage in rows(journal, names):
        require(
            len(q) == len(names) and all(0 <= n <= c for n, c in zip(q, caps)),
            f"cap at {index}",
        )
        require(total == sum(a * b for a, b in zip(q, price)), f"nominal row {index}")
        require(target - allowance <= total <= target, f"nominal interval row {index}")
        group_order = tuple(q[i] for group in groups for i in group)
        require(
            previous is None or group_order > previous, f"unique ordered row {index}"
        )
        previous = group_order
        for group, budget in zip(groups, budgets, strict=True):
            subtotal = sum(q[i] * price[i] for i in group)
            require(abs(subtotal - budget) <= allowance, f"group bound row {index}")
        exact = sum(a * b for a, b in zip(q, unit))
        require(amount == exact, f"exact reserve row {index}")
        require(funded is (exact <= cash), f"cash row {index}")
        if funded:
            key = (total, exact)
            distance = sum(abs(a - b) * p for a, b, p in zip(q, s, price))
            rank = (distance, q)
            if key not in best_controls or rank < best_controls[key]:
                best_controls[key] = rank
        counts[stage] += 1
    require(sum(counts.values()) == population, "vector count")
    require(counts["reference_unfunded"] == 0, "funding of reference")
    j, f, covariance = forecast(frozen, submission, book, names, price, limit)
    sampled = 0

    def quadratic(t, q):
        weights = [q_i * p_i / t for q_i, p_i in zip(q, price)]
        return fsum(
            weights[i] * fsum(weights[k] * float(value) for k, value in enumerate(row))
            for i, row in enumerate(covariance)
        )

    for index, total, amount, q, funded, control, stage in rows(journal, names):
        expected = best_controls[(total, amount)][1] if funded else None
        require(
            (tuple(control) if control is not None else None) == expected,
            f"nearest control row {index}",
        )
        if funded and q == expected:
            require(stage == "matched_control", f"matched row {index}")
        if funded and q != expected and index % 4603 == 1:
            near = quadratic(total, q) - quadratic(total, expected)
            require(
                abs(near + 1e-15) > 1e-20
                and (stage == "variance_pass") == (near < -1e-15),
                f"variance row {index}",
            )
            for coef in (j, f):
                score, mask, outcomes = explicit_masks(q, expected, coef)
                require(
                    isclose(
                        score,
                        outcomes[0 if mask is None else 1 + mask],
                        rel_tol=1e-13,
                        abs_tol=1e-12,
                    ),
                    f"explicit mask row {index}",
                )
            sampled += 1
    selection = submission["selection"]
    details = {}
    for role, value in selection["packages"].items():
        q = tuple(int(value["buy_lots"][name]) for name in names)
        t = sum(a * b for a, b in zip(q, price))
        r = sum(a * b for a, b in zip(q, unit))
        m = best_controls[(t, r)][1]
        require(
            tuple(int(value["matched_lots"][name]) for name in names) == m,
            f"package control {role}",
        )
        detail = {}
        for label, coef in (("limit_conditioned", j), ("full_execution", f)):
            minimum, mask, outcomes = explicit_masks(q, m, coef)
            recorded = value[label]
            require(
                recorded["worst_cancelled_id"]
                == (None if mask is None else names[mask]),
                f"package mask {role}/{label}",
            )
            require(
                isclose(
                    recorded["worst_gap_usd"], minimum, rel_tol=1e-13, abs_tol=1e-12
                ),
                f"package minimum {role}/{label}",
            )
            for name, score in zip(names, outcomes[1:], strict=True):
                require(
                    isclose(
                        recorded["gap_by_cancelled_id_usd"][name],
                        score,
                        rel_tol=1e-13,
                        abs_tol=1e-12,
                    ),
                    f"package mask scenario {role}/{label}",
                )
            detail[label] = minimum
        details[role] = detail
    require(counts["cash_rejected"] == selection["cash_rejected"], "cash counts")
    require(
        counts["matched_control"]
        == selection["matched_controls"]
        == len(best_controls),
        "controls count",
    )
    require(counts["variance_pass"] == selection["variance_eligible"], "eligible count")
    inspect_hashes(frozen, hashes, native)
    return {
        "rows_exact_cash_and_nearest_control": sum(counts.values()),
        "matched_groups": len(best_controls),
        "stages": dict(sorted(counts.items())),
        "sampled_variance_and_explicit_masks": sampled,
        "package_explicit_mask_minima_usd": details,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--native", required=True, type=Path)
    parser.add_argument("--pins", required=True, type=Path)
    parser.add_argument("--pins-sha256", required=True)
    args = parser.parse_args()
    require(digest(args.pins) == args.pins_sha256, "external pin manifest SHA")
    raw = json.loads(args.pins.read_bytes())
    require(raw["launch_commit"] == RUN, "external pin revision")
    hashes = raw["files_sha256"]
    print(json.dumps(audit(args.frozen, hashes, args.native), sort_keys=True))


if __name__ == "__main__":
    main()
