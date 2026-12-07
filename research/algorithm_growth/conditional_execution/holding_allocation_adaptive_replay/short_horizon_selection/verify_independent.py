"""Independent lower-variance frontier with true annual gaps and cancellation risk."""

import argparse
import json
import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction
from hashlib import sha256
from itertools import product
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

HERE = Path(__file__).resolve().parent
TAGS = ("small_capacity", "large_capacity", "all")


def gap(returns, wealth, delta):
    change = returns @ delta
    end = wealth + change
    if not np.isfinite(end).all() or (end <= 0).any():
        return None
    relative = change / wealth
    logs = np.log(end) - np.log(wealth)
    near = np.abs(relative) < 0.5
    logs[near] = np.log1p(relative[near])
    return float(logs.mean())


def calc(data, net, cov, cash, settings):
    ids = data["ids"]
    marks = data["marks"]
    base = data["baseline"]
    caps = data["caps"]
    limits = data["limits"]
    nav = data["nav"]
    fee = data["fee"]
    groups = data["groups"]
    n = len(ids)
    assert ids == sorted(ids) and len(set(ids)) == n
    prices = [int(x * 100) for x in marks]
    assert all(Fraction(m) * 100 == p for (m, p) in zip(marks, prices, strict=True))
    target = sum(q * p for (q, p) in zip(base, prices, strict=True))
    slack = target * settings["slack_pct"] // 100
    b1 = sum(base[i] * prices[i] for i in groups[TAGS[0]])
    b2 = target - b1
    middle = n // 2
    assert n <= settings["max_names"] and target <= settings["max_target_cents"]
    half_sizes = [
        np.prod([c + 1 for c in caps[:middle]], dtype=object),
        np.prod([c + 1 for c in caps[middle:]], dtype=object),
    ]
    if max(half_sizes) > 2000000:
        raise RuntimeError("half_cartesian_limit")
    tail = []
    for row in product(*(range(c + 1) for c in caps[middle:])):
        total = sum(q * p for (q, p) in zip(row, prices[middle:], strict=True))
        if total <= target:
            tail.append((total, row))
    tail.sort()
    tail_totals = [x[0] for x in tail]
    levels = defaultdict(list)
    geometry = set()
    count = cash_rejected = 0
    for left in product(*(range(c + 1) for c in caps[:middle])):
        val = sum(q * p for (q, p) in zip(left, prices[:middle], strict=True))
        lo = bisect_left(tail_totals, target - slack - val)
        hi = bisect_right(tail_totals, target - val)
        for part, right in tail[lo:hi]:
            row = left + right
            total = val + part
            small = sum(row[i] * prices[i] for i in groups[TAGS[0]])
            large = total - small
            if abs(small - b1) > slack or abs(large - b2) > slack:
                continue
            count += 1
            if count > settings["max_vectors"]:
                raise RuntimeError("vector_limit")
            geometry.add(total)
            reserve = sum(
                (D(q) * lim * (1 + fee) for (q, lim) in zip(row, limits, strict=True)),
                D(0),
            )
            if reserve > cash:
                cash_rejected += 1
                continue
            distance = sum(
                abs(q - old) * price
                for (q, old, price) in zip(row, base, prices, strict=True)
            )
            levels[total].append((distance, row, reserve))
    assert target in levels and min(levels[target], key=lambda r: (r[0], r[1]))[
        1
    ] == tuple(base)
    variance_rejected = growth_rejected = 0
    admissible = []
    candidates = []
    for total, rows in sorted(levels.items()):
        (_, q0, _) = min(rows, key=lambda r: (r[0], r[1]))
        w0 = np.array(
            [
                float(Fraction(q * m) / Fraction(D(total) / 100))
                for (q, m) in zip(q0, marks, strict=True)
            ]
        )
        basevar = float(w0 @ cov @ w0)
        for distance, row, reserve in rows:
            if row == q0:
                continue
            w = np.array(
                [
                    float(Fraction(q * m) / Fraction(D(total) / 100))
                    for (q, m) in zip(row, marks, strict=True)
                ]
            )
            variance = float(w @ cov @ w)
            if (
                not np.isfinite(variance)
                or not variance < basevar - settings["min_variance_drop"]
            ):
                variance_rejected += 1
                continue
            gaps = {}
            for tag in TAGS:
                cols = groups[tag]
                returns = net[:, cols]
                wealth = 1 + returns @ np.array(
                    [float(Fraction(q0[i] * marks[i]) / Fraction(nav)) for i in cols]
                )
                delta = np.array(
                    [
                        float(Fraction((row[i] - q0[i]) * marks[i]) / Fraction(nav))
                        for i in cols
                    ]
                )
                gaps[tag] = gap(returns, wealth, delta)
            if any(v is None or not np.isfinite(v) or v < 0 for v in gaps.values()):
                growth_rejected += 1
            improvement = (basevar - variance) / basevar
            candidates.append(
                (
                    -improvement,
                    -total,
                    row,
                    q0,
                    variance,
                    basevar,
                    gaps,
                    reserve,
                    min(rows, key=lambda r: (r[0], r[1]))[0],
                )
            )
            admissible.append(row)
    candidates.sort(key=lambda x: (x[0], x[1], x[2]))
    selected = candidates[0] if candidates else None
    return {
        "target_cents": target,
        "allowance_cents": slack,
        "enumerated_vectors": count,
        "geometric_total_levels": len(geometry),
        "geometric_duplicate_level_vectors": count - len(geometry),
        "cash_rejected": cash_rejected,
        "cash_feasible_vectors": count - cash_rejected,
        "distinct_total_levels": len(levels),
        "duplicate_level_vectors": sum(len(rows) - 1 for rows in levels.values()),
        "controls": len(levels),
        "matched_levels": sum(len(rows) > 1 for rows in levels.values()),
        "alternatives": sum(len(rows) - 1 for rows in levels.values()),
        "variance_rejected": variance_rejected,
        "group_growth_rejected": growth_rejected,
        "admissible_alternatives": len(admissible),
        "selected": selected,
        "candidates": candidates,
        "cartesian_half_sizes": [int(x) for x in half_sizes],
    }


def robust(ids, marks, limits, fee, law, row, control, threshold):
    means = np.mean(law, axis=0)
    contributions = []
    for key, mark, limit, mean, q, q0 in zip(
        ids, marks, limits, means, row, control, strict=True
    ):
        unit = float(mark) * float(mean) - float(limit * (1 + fee) - mark)
        contributions.append((key, (q - q0) * unit))
    total = math.fsum(v for (_, v) in contributions)
    positive = sorted(
        ((k, v) for (k, v) in contributions if v > 0), key=lambda x: (-x[1], x[0])
    )
    witness = positive[0] if positive else None
    worst = total - (witness[1] if witness else 0)
    return {
        "expected_k0_usd": total,
        "worst_k1_usd": worst,
        "worst_canceled_id": witness[0] if witness else None,
        "worst_removed_expected_usd": witness[1] if witness else 0.0,
        "passes_strict_guard": worst > threshold,
        "per_name": {k: v for (k, v) in contributions},
    }


def archive_check(args):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.marked_budget_frontier import (
        run as loader,
    )

    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    rawp = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(rawp)
    assert (
        sha256(rawp).hexdigest()
        == "4107a117fa8fb80457af6eae7f9d55d70dccfd88f611a4b028623374dade0fae"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "2999c499d519d5c493e374b9ff70935a84f30b3de84a09cae92dcee077b44902"
    )
    assert sha256(rawp).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    source32 = json.loads(
        (HERE.parent / "fill_robust_candidate/protocol.json").read_bytes()
    )
    old32 = json.loads((HERE.parent / "fill_robust_candidate/result.json").read_bytes())
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "states": {},
        "scope": "conditional 21-session expected contribution and annual design diagnostics; shared signal reconstruction, no new M05 or trade",
    }
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.object(
            p19.GATE,
            "independent_assess",
            p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        for state in source32["states"]:
            day = state["signal"]
            source = json.loads((HERE.parent / state["source_result"]).read_bytes())
            _, stateargs, _, _, _ = loader.inputs_for_state(state, source)
            _, context, _, _, _, prices, nav, cash, fee, _, _, native = stateargs
            names, _, law, _, _, design, _ = context
            buys = sorted((k, int(q), D(lim)) for k, q, lim in native[1] if q > 0)
            ids = [k for k, _, _ in buys]
            marks = [prices[k] for k in ids]
            limits = [lim for _, _, lim in buys]
            original = [q for _, q, _ in buys]
            orders = source["books"]["group_repeat"]["execution"][day]["orders"]
            base_map = {
                r["security_id"]: int(D(r["lots"])) for r in orders if D(r["lots"]) > 0
            }
            base = [base_map.get(k, 0) for k in ids]
            maximum = max(q * m for q, m in zip(base, marks, strict=True))
            caps = [
                min(q, int(maximum // m)) for q, m in zip(original, marks, strict=True)
            ]
            rank = sorted(
                range(len(ids)), key=lambda i: (marks[i] * original[i], ids[i])
            )
            mid = len(ids) // 2
            groups = {
                TAGS[0]: rank[:mid],
                TAGS[1]: rank[mid:],
                "all": list(range(len(ids))),
            }
            columns = [names.index(k) for k in ids]
            sublaw = law[:, columns]
            cost = [
                lim * (1 + fee) - mark for lim, mark in zip(limits, marks, strict=True)
            ]
            net = design[:, -1, :][:, columns] - np.array(
                [float(c / m) for c, m in zip(cost, marks, strict=True)]
            )
            cov = np.atleast_2d(np.cov(sublaw, rowvar=False, ddof=1))
            data = {
                "ids": ids,
                "marks": marks,
                "baseline": base,
                "caps": caps,
                "limits": limits,
                "nav": nav,
                "fee": fee,
                "groups": groups,
            }
            assert sum(q * m for q, m in zip(base, marks, strict=True)) == D(
                state["baseline_buy_marked_usd"]
            )
            assert (
                sum(q * lim * (1 + fee) for q, lim in zip(base, limits, strict=True))
                == D(state["baseline_buy_reserve_usd"])
                <= cash
            )
            computed = calc(data, net, cov, cash, source32["search"])
            expected = result["states"][day]
            rows = []
            assert (
                len(computed["candidates"])
                == len(expected["candidates"])
                == protocol["search"]["expected_lower_variance_pairs"][day]
            )
            oldrows = old32["states"][day]["candidates"]
            kept = []
            for index, candidate in enumerate(computed["candidates"], 1):
                neg, nt, row, q0, variance, var0, gaps, reserve, distance = candidate
                reported = expected["candidates"][index - 1]
                assert (
                    list(row) == reported["candidate_lots"]
                    and list(q0) == reported["control_lots"]
                    and -nt == reported["total_cents"]
                )
                assert (
                    abs(variance - reported["variance"]) < 1e-12
                    and abs(var0 - reported["control_variance"]) < 1e-12
                )
                for tag in TAGS:
                    assert (
                        abs(gaps[tag] - reported["design_mean_log_gaps"][tag]) < 1e-12
                    )
                assert distance == reported["control_distance_cents"]
                assert D(reserve) == D(reported["reserves_usd"]["candidate"]) <= cash
                assert (
                    sum(
                        (
                            D(q) * lim * (1 + fee)
                            for q, lim in zip(q0, limits, strict=True)
                        ),
                        D(0),
                    )
                    == D(reported["reserves_usd"]["control"])
                    <= cash
                )
                for tag in TAGS[:2]:
                    assert (
                        sum(row[i] * int(marks[i] * 100) for i in groups[tag])
                        == reported["group_budgets_cents"][tag]["candidate"]
                    )
                    assert (
                        sum(q0[i] * int(marks[i] * 100) for i in groups[tag])
                        == reported["group_budgets_cents"][tag]["control"]
                    )
                failures = [
                    tag
                    for tag in TAGS
                    if gaps[tag] is None or not np.isfinite(gaps[tag]) or gaps[tag] < 0
                ]
                assert failures == reported["annual_failing_masks"]
                annual_pass = not failures
                assert (
                    annual_pass == reported["annual_growth_pass"]
                    and not reported["actual_annual_growth_used_for_selection"]
                )
                r = robust(
                    ids,
                    marks,
                    limits,
                    fee,
                    sublaw,
                    row,
                    q0,
                    protocol["search"]["minimum_expected_usd"],
                )
                rr = reported["robustness"]
                for key in (
                    "expected_k0_usd",
                    "worst_k1_usd",
                    "worst_removed_expected_usd",
                ):
                    assert abs(r[key] - rr[key]) < 1e-10
                assert (
                    r["worst_canceled_id"] == rr["worst_canceled_id"]
                    and r["passes_strict_guard"] == rr["passes_strict_guard"]
                )
                assert all(
                    abs(r["per_name"][v["security_id"]] - v["expected_delta_usd"])
                    < 1e-10
                    for v in rr["per_name"]
                )
                switch = {
                    k: q - qq for k, q, qq in zip(ids, row, q0, strict=True) if q != qq
                }
                assert switch == {
                    x["security_id"]: x["candidate_minus_control_lots"]
                    for x in reported["lot_differences"]
                }
                if annual_pass:
                    kept.append((row, q0))
                rows.append(
                    {
                        "rank": index,
                        "total_cents": -nt,
                        "ids": ids,
                        "candidate_lots": list(row),
                        "control_lots": list(q0),
                        "candidate_reserve_usd": str(reserve),
                        "control_reserve_usd": reported["reserves_usd"]["control"],
                        "relative_variance_reduction": -neg,
                        "annual_gaps": gaps,
                        "annual_failing_masks": failures,
                        "switch": switch,
                        "expected_k0_usd": r["expected_k0_usd"],
                        "worst_k1_usd": r["worst_k1_usd"],
                        "worst_canceled_id": r["worst_canceled_id"],
                        "robust": r["passes_strict_guard"],
                    }
                )
            assert (
                len(kept)
                == len(oldrows)
                == protocol["search"]["expected_pairs_passing_annual_growth"][day]
            )
            assert [(list(a), list(b)) for a, b in kept] == [
                (r["candidate_lots"], r["control_lots"]) for r in oldrows
            ]
            compare = expected["comparison"]
            survivors = [r for r in rows if r["robust"]]
            assert (
                compare["variance_eligible"] == len(rows)
                and compare["annual_pass"] == len(kept)
                and compare["annual_rejected"] == len(rows) - len(kept)
                and compare["robust_candidates"] == len(survivors)
            )
            if survivors:
                assert (
                    compare["selected"]["candidate_lots"]
                    == survivors[0]["candidate_lots"]
                )
                assert (
                    compare["selected"]["control_lots"] == survivors[0]["control_lots"]
                )
            out["states"][day] = {
                "pairs": len(rows),
                "annual_pass": len(kept),
                "annual_rejected": len(rows) - len(kept),
                "unique_switches": len(
                    {tuple(sorted(r["switch"].items())) for r in rows}
                ),
                "robust_candidates": len(survivors),
                "selected": survivors[0] if survivors else None,
                "candidates": rows,
            }
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P33 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    ids = ["a", "b", "c"]
    r = robust(
        ids,
        [D(10)] * 3,
        [D(10)] * 3,
        D(0),
        np.array([[0.1, 0.2, -0.1], [0.1, 0.2, -0.1]]),
        [2, 1, 0],
        [1, 1, 1],
        1e-9,
    )
    assert (
        abs(r["expected_k0_usd"] - 2) < 1e-12
        and abs(r["worst_k1_usd"] - 1) < 1e-12
        and r["passes_strict_guard"]
    )
    print("synthetic common cancellation passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--result-sha256")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.result_sha256:
        parser.error("frozen result SHA and GO required")
    archive_check(args)


if __name__ == "__main__":
    main()
