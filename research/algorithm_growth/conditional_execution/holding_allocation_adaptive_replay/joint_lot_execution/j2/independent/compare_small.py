"""Сравнить малые задачи с независимым оракулом, A2 и реализацией J2."""

import json
from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
from math import inf, isclose, nextafter
from pickle import dump
from unittest.mock import patch

from oracle import (
    GAIN_EPSILON,
    VARIANCE_EPSILON,
    Quote,
    crafted,
    decimal_text,
    direct_oracle,
    geometry,
    masked_gaps,
    productive_prefix_work,
    samples,
    variance,
    wire_small,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    selection as a2,
)


def original(quotes, cash, covariance, forecasts):
    buys = tuple(
        a2.Buy(
            quote.security_id,
            quote.price,
            Decimal(quote.limit),
            quote.group,
            quote.cap,
            quote.reference,
        )
        for quote in quotes
    )
    norm_cash = Decimal(decimal_text(cash))
    cov = tuple(tuple(float(value) for value in row) for row in covariance)
    models = {
        role: a2.Forecast(
            (1.0,) * len(quotes), tuple(map(float, values)), (0.0,) * len(quotes)
        )
        for role, values in forecasts.items()
    }
    recorded = {}
    source = a2.enumerate_buckets

    def capture(*args, **kwargs):
        groups = source(*args, **kwargs)
        recorded.update(
            (q, (nominal, Fraction(reserve)))
            for (nominal, reserve), vectors in groups.items()
            for q in vectors
        )
        return groups

    with patch.object(a2, "enumerate_buckets", capture):
        packs, receipt = a2.select(buys, norm_cash, cov, models["J"], models["F"])
    return (buys, norm_cash, cov, models["J"], models["F"]), packs, receipt, recorded


def same_float(theirs, ours):
    return isclose(theirs, float(ours), rel_tol=1e-13, abs_tol=1e-18)


def compare_masks(real, q, m, values, names):
    score, index, explicit = masked_gaps(q, m, values)
    assert same_float(real["worst_gap_usd"], score)
    assert real["worst_cancelled_id"] == (None if index is None else names[index])
    assert same_float(real["gap_without_cancellation_usd"], explicit[0])
    assert real["gap_by_cancelled_id_usd"].keys() == set(names)
    for name, value in zip(names, explicit[1:], strict=True):
        assert same_float(real["gap_by_cancelled_id_usd"][name], value), name
    return len(explicit)


def compare_original(case):
    quotes, _cash, covariance, forecasts = case
    packs, detail, counters, status = direct_oracle(*case)
    args, original_packs, original_receipt, feasible = original(*case)
    assert original_packs == packs, ("packs", original_packs, packs)
    assert original_receipt["status"] == status
    assert feasible == {
        q: tuple(row[:2]) for q, row in detail.items() if row[3] != "cash_rejected"
    }
    for ours, theirs in (
        ("N", "enumerated_vectors"),
        ("cash", "cash_rejected"),
        ("eligible", "variance_eligible"),
    ):
        assert counters[ours] == original_receipt[theirs], (
            ours,
            counters[ours],
            original_receipt[theirs],
        )
    masks = 0
    if "packages" in original_receipt:
        assert counters["buckets"] == original_receipt["paired_buckets"]
        names = tuple(quote.security_id for quote in quotes)
        for role, facts in original_receipt["packages"].items():
            q = packs[role]
            nominal, reserve, matched, _, _ = detail[q]
            assert tuple(facts["buy_lots"].values()) == q
            assert tuple(facts["matched_lots"].values()) == matched
            assert facts["total_cents"] == nominal
            assert Fraction(facts["reserve_usd"]) == reserve
            assert same_float(
                facts["variance"], variance(q, quotes, covariance, nominal)
            )
            assert same_float(
                facts["matched_variance"],
                variance(matched, quotes, covariance, nominal),
            )
            masks += compare_masks(
                facts["limit_conditioned"], q, matched, forecasts["J"], names
            )
            masks += compare_masks(
                facts["full_execution"], q, matched, forecasts["F"], names
            )
        for role in forecasts:
            assert (
                counters[f"positive_{role}"]
                == original_receipt["positive_candidates"][role]
            )
        for q, (_, _, matched, _, scores) in detail.items():
            for role in scores:
                values = forecasts[role]
                forecast = a2.Forecast(
                    (1.0,) * len(names), tuple(map(float, values)), (0.0,) * len(names)
                )
                masks += compare_masks(
                    a2.measure(q, matched, forecast, names), q, matched, values, names
                )
    return args, original_packs, original_receipt, detail, counters, masks


def compare_j2(case, original_evidence, check_limits):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
        selection as j2,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2.traversal import (
        SearchLimits,
    )

    quotes, _, _, _ = case
    args, original_packs, original_receipt, detail, counters, _ = original_evidence
    journal = BytesIO()
    packs, receipt = j2.select(*args, journal=journal)
    assert packs == original_packs, ("packages", packs, original_packs)
    for key in (
        "status",
        "reason",
        "complete",
        "enumerated_vectors",
        "cash_rejected",
        "variance_eligible",
    ):
        assert receipt[key] == original_receipt[key], (
            key,
            receipt[key],
            original_receipt[key],
        )
    for key in ("packages", "winners", "positive_candidates", "paired_buckets"):
        if key in original_receipt:
            assert receipt[key] == original_receipt[key], (
                key,
                receipt[key],
                original_receipt[key],
            )
    rows = len(detail)
    if geometry(quotes)[1] == 0:
        return rows
    expected_wire = b"".join(wire_small(quotes, detail))
    actual_wire = journal.getvalue()
    if actual_wire != expected_wire:
        for number, (actual, expected) in enumerate(
            zip(actual_wire.splitlines(), expected_wire.splitlines()), 1
        ):
            if actual != expected:
                raise AssertionError(("first_different_row", number, actual, expected))
        raise AssertionError(
            (
                "canonical_rows",
                len(actual_wire.splitlines()),
                len(expected_wire.splitlines()),
            )
        )
    assert receipt["canonical_sha256"] == sha256(expected_wire).hexdigest()
    assert receipt["canonical_rows"] == rows
    work = productive_prefix_work(quotes)
    for ours, theirs in (
        ("W", "work"),
        ("pairs", "pair_trials"),
        ("roots", "group_roots"),
        ("shifts", "group_shifts"),
        ("probes", "group_trials"),
        ("leaves", "group_leaves"),
    ):
        assert receipt[theirs] == work[ours], (theirs, receipt[theirs], work[ours])
    assert receipt["nominal_rejected"] == work["pairs"] - counters["N"]
    if check_limits:
        exact_packs, exact = j2.select(
            *args, limits=SearchLimits(work=work["W"], vectors=counters["N"])
        )
        assert exact_packs == packs and exact["complete"] is True
        fallback_lots = original_packs["S"]
        too_small = (
            ("j2_work_limit", work["W"] - 1, counters["N"]),
            ("j2_vector_limit", work["W"], counters["N"] - 1),
        )
        for reason, max_work, max_vectors in too_small:
            partial_journal = BytesIO()
            partial, stopped = j2.select(
                *args,
                limits=SearchLimits(work=max_work, vectors=max_vectors),
                journal=partial_journal,
            )
            assert stopped["status"] == "incomplete" and stopped["complete"] is False
            assert stopped["reason"] == reason, (reason, stopped["reason"])
            assert all(q == fallback_lots for q in partial.values())
            assert stopped["work"] <= max_work
            assert stopped["enumerated_vectors"] <= max_vectors
            assert (
                stopped["work"] == max_work
                if reason == "j2_work_limit"
                else stopped["enumerated_vectors"] == max_vectors
            )
            wire = partial_journal.getvalue()
            assert stopped["partial_sha256"] == sha256(wire).hexdigest()
            assert stopped["canonical_sha256"] is None
            header, *partial_rows = [json.loads(row) for row in wire.splitlines()]
            assert header == [
                "j2-candidates-partial-v1",
                [quote.security_id for quote in quotes],
            ]
            assert (
                len(partial_rows)
                == stopped["partial_rows"]
                == stopped["enumerated_vectors"]
            )
            original_rows = expected_wire.splitlines()[1 : 1 + len(partial_rows)]
            for row, complete_line in zip(partial_rows, original_rows, strict=True):
                assert row[:4] == json.loads(complete_line)[:4]
                assert row[4:] == [
                    None,
                    "pending_control" if row[3] else "cash_rejected",
                ]
    return rows


def edge_probes(baseline_only):
    quotes = tuple(Quote(f"E{i}", 100, "1.01", i % 2, 1, int(i < 2)) for i in range(4))
    cov = tuple(tuple(int(i == j and i < 2) for j in range(4)) for i in range(4))
    e = GAIN_EPSILON
    results = []
    for value, expected in (
        (e - Fraction(1, 10**24), False),
        (e, False),
        (e + Fraction(1, 10**24), True),
        (e + Fraction(1, 10**27), False),
    ):
        coeffs = {role: (0, 0, value, value) for role in ("J", "F")}
        case = (quotes, Fraction(3), cov, coeffs)
        args, packs, receipt, _ = original(*case)
        assert receipt["winners"] == {"J": expected, "F": expected}
        _, _, proper, _ = direct_oracle(*case)
        exact = proper["positive_J"] > 0
        results.append(
            {
                "forecast": str(value),
                "equality": "UNKNOWN" if exact != expected else "MATCH",
                "exact_winner": exact,
                "machine_winner": expected,
            }
        )
        if not baseline_only:
            from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
                selection as j2,
            )

            chosen, j2_receipt = j2.select(*args)
            assert chosen == packs
            assert j2_receipt["winners"] == receipt["winners"]
            assert j2_receipt["positive_candidates"] == receipt["positive_candidates"]
    return results


def variance_probes(baseline_only):
    quotes = tuple(Quote(f"V{i}", 100, "1.01", i % 2, 1, int(i < 2)) for i in range(4))
    coeffs = {role: (0, 0, Fraction(1, 8), Fraction(1, 8)) for role in ("J", "F")}
    outcomes = []
    for offset in (-Fraction(1, 10**29), 0, Fraction(1, 10**29)):
        base = 2 * (VARIANCE_EPSILON + offset)
        cov = tuple(
            tuple(base if i == j and i < 2 else 0 for j in range(4)) for i in range(4)
        )
        case = (quotes, Fraction(3), cov, coeffs)
        args, packs, receipt, _ = original(*case)
        assert receipt["variance_eligible"] == int(offset > 0)
        assert direct_oracle(*case)[2]["eligible"] == int(offset > 0)
        if not baseline_only:
            from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
                selection as j2,
            )

            ours, actual = j2.select(*args)
            assert (
                ours == packs
                and actual["variance_eligible"] == receipt["variance_eligible"]
            )
        outcomes.append(receipt["variance_eligible"])
    return outcomes


def band_probes(baseline_only):
    e = 1e-9
    score = nextafter(nextafter(e, inf), inf)
    maximum = score + e
    better_rank = (score, 3, 5, (0, 1))
    assert maximum - score == e
    layouts = [
        ([(maximum, 2, 3, (1, 0)), better_rank], better_rank),
        ([(nextafter(maximum, inf), 2, 3, (1, 0)), better_rank], None),
        (
            [
                (0.25 + 1.5e-9, 2, 3, (1, 0)),
                (0.25 + 0.75e-9, 3, 5, (0, 1)),
                (0.25, 4, 5, (0, 0)),
            ],
            (0.25 + 0.75e-9, 3, 5, (0, 1)),
        ),
        (
            [(score, 5, 6, (0, 0)), (score, 5, 5, (0, 1)), (score, 5, 5, (1, 0))],
            (score, 5, 5, (0, 1)),
        ),
    ]
    for values, expected in layouts:
        expected = values[0] if expected is None else expected
        assert a2.choose_winner(values) == expected
        if not baseline_only:
            from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
                selection as j2,
            )

            stream = BytesIO()
            for value, total, amount, q in values:
                dump((total, amount, q, (value,)), stream)
            picked = j2.winners(
                stream,
                {"J": max(item[0] for item in values)},
                {"positive_candidates": {"J": len(values)}},
            )
            assert picked["J"] == (-expected[1], expected[2], expected[3])
    return len(layouts)


def precision_probes():
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
        selection as j2,
    )

    f = a2.Forecast((1,), (0,), (0,))
    buy = a2.Buy("P", 100, Decimal("1.01"), 0, 1, 1)
    for cash, rejected in (
        ("1.010303", 0),
        ("1.0103029999999999999999999999999999999999999", 1),
    ):
        _, receipt = j2.select((buy,), Decimal(cash), ((1,),), f, f)
        assert receipt["complete"] is True and receipt["cash_rejected"] == rejected
    unrepresentable = a2.Buy("P", 100, Decimal("1." + "0" * 40 + "1"), 0, 1, 1)
    _, receipt = j2.select((unrepresentable,), Decimal(3), ((1,),), f, f)
    assert receipt["complete"] is False
    assert receipt["reason"] == "j2_reserve_precision"
    return {"equal_cash": True, "below_cash": False, "precision_fail_closed": True}


def h2_oracle():
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.h2 import (
        study,
    )

    names = tuple("ABCZ")
    quotes = tuple(Quote(name, 10000, "105", 0, 1, int(name == "Z")) for name in names)
    cov = tuple(
        tuple(
            Fraction("0.1" if name == "Z" else "0.01") if i == j else 0
            for j in range(len(names))
        )
        for i, name in enumerate(names)
    )
    a = (100,) * len(names)
    b = (25, 80, 45, 100)
    forced = (8, 5, 4, -50)
    gated = (6, 2, 7, -50)
    hybrid = tuple(
        Fraction(first * full, all_paths)
        for all_paths, first, full in zip(a, b, forced, strict=True)
    )
    forecasts = {"F": forced, "H": hybrid, "J": gated}
    expected, detail, counters, state = direct_oracle(
        quotes, Fraction(150), cov, forecasts
    )
    args, _, _, _ = original(quotes, Fraction(150), cov, {"F": forced, "J": gated})
    stats = study.moments((0.5, 0.875, 0.5, 1), a, b, forced, gated)
    assert tuple(map(float, hybrid)) == stats.H
    rows = []
    receipt, winners, pairs = study.search(*args[:3], stats, emit=rows.append)
    assert receipt["status"] == state
    assert receipt["enumerated_vectors"] == counters["N"]
    assert receipt["variance_eligible"] == counters["eligible"]
    expected_wire = b"".join(wire_small(quotes, detail))
    assert receipt["canonical_sha256"] == sha256(expected_wire).hexdigest()
    for row in rows:
        _, amount, match, _, full_scores = detail[row["lots"]]
        assert Fraction(row["reserve_usd"]) == amount and row["matched_lots"] == match
        for role, (_, _, explicit) in full_scores.items():
            values = row["scores"][role]["score_by_mask"]
            assert all(
                same_float(got, expected)
                for got, expected in zip(values, explicit, strict=True)
            )
    assert all(
        result["different_order"] and result["l1_lots"] == 2
        for result in pairs.values()
    )
    result = {}
    for role, name in zip(("F", "H", "J"), "ABC", strict=True):
        q = expected[role]
        score, mask, explicit = detail[q][4][role]
        packet = winners[role]
        scores = packet["scores"][role]
        assert packet["lots"] == q
        assert packet["matched_lots"] == expected["S"] == (0, 0, 0, 1)
        assert scores["minimum_score"] == float(score)
        assert scores["worst_mask_index"] == mask + 1
        assert scores["score_by_mask"] == tuple(map(float, explicit))
        assert q[names.index(name)] == 1
        result[role] = {"winner": name, "score": str(score), "mask": names[mask]}
    control = next(row for row in rows if row["stage"] == "matched_control")
    assert all(
        control["scores"][role]["score_by_mask"] == (0.0,) * 5 for role in forecasts
    )
    return result


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--a2-only", action="store_true")
    args = cli.parse_args()
    combined = Counter()
    edge_cases = tuple(crafted())
    for i, case in enumerate((*edge_cases, *samples())):
        try:
            evidence = compare_original(case)
            combined.update(evidence[4])
            combined["explicit_masks"] += evidence[5]
            combined["cases"] += 1
            combined["status_" + evidence[2]["status"]] += 1
            if not args.a2_only:
                combined["canonical_rows"] += compare_j2(
                    case, evidence, i < len(edge_cases)
                )
        except Exception as error:
            raise AssertionError(("first_counterexample", i, case)) from error
    result = {
        "small": combined,
        "thresholds": edge_probes(args.a2_only),
        "variance_threshold": variance_probes(args.a2_only),
        "band_probes": band_probes(args.a2_only),
    }
    if not args.a2_only:
        result["reserve"] = precision_probes()
        result["h2_oracle"] = h2_oracle()
    print(json.dumps(result, sort_keys=True))
