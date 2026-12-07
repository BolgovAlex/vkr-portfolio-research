"""Independent matched frontier and common cancellation robustness."""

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
                continue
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
    total = math.fsum(v for _, v in contributions)
    positive = sorted(
        ((k, v) for k, v in contributions if v > 0), key=lambda x: (-x[1], x[0])
    )
    witness = positive[0] if positive else None
    worst = total - (witness[1] if witness else 0)
    return {
        "expected_k0_usd": total,
        "worst_k1_usd": worst,
        "worst_canceled_id": witness[0] if witness else None,
        "worst_removed_expected_usd": witness[1] if witness else 0.0,
        "passes_strict_guard": worst > threshold,
        "per_name": {k: v for k, v in contributions},
    }


def archive_check(args):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.marked_budget_frontier import (
        run as source_loader,
    )

    raw = (HERE / "result.json").read_bytes()
    assert sha256(raw).hexdigest() == args.result_sha256
    result = json.loads(raw)
    proto_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(proto_raw)
    assert (
        sha256(proto_raw).hexdigest()
        == "d6a993ecde2fa2da283bb91f67dca9aa24cb342aa75a872f98b208411cc8a8e7"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "778c96d4d2712414b60156ee7b043aa7b10875422a249a32af04b3a21661f65e"
    )
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    p27 = json.loads((HERE.parent / "marked_budget_frontier/result.json").read_bytes())
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "states": {},
        "scope": "conditional design pairs and common cancellation only; shared source reconstruction, no new candidate M05 or execution",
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
        for state in protocol["states"]:
            source = json.loads((HERE.parent / state["source_result"]).read_bytes())
            _, stateargs, _, _scenario, _ = source_loader.inputs_for_state(
                state, source
            )
            _, context, _, _, _, prices, nav, cash, fee, _, _, native = stateargs
            names, _, law, _, _, design, _ = context
            buys = sorted((k, int(q), D(lim)) for k, q, lim in native[1] if q > 0)
            ids = [k for k, _, _ in buys]
            marks = [prices[k] for k in ids]
            limits = [lim for _, _, lim in buys]
            original = [q for _, q, _ in buys]
            orders = source["books"]["group_repeat"]["execution"][state["signal"]][
                "orders"
            ]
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
            middle = len(ids) // 2
            groups = {
                TAGS[0]: rank[:middle],
                TAGS[1]: rank[middle:],
                "all": list(range(len(ids))),
            }
            columns = [names.index(k) for k in ids]
            subset_law = law[:, columns]
            cost = [
                lim * (1 + fee) - mark for lim, mark in zip(limits, marks, strict=True)
            ]
            net = design[:, -1, :][:, columns] - np.array(
                [float(c / m) for c, m in zip(cost, marks, strict=True)]
            )
            cov = np.atleast_2d(np.cov(subset_law, rowvar=False, ddof=1))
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
            calculated = calc(data, net, cov, cash, protocol["search"])
            expected = result["states"][state["signal"]]
            summary = expected["summary"]
            p27prev = p27["states"][state["signal"]]["diagnostic"]
            for key in (
                "enumerated_vectors",
                "cash_rejected",
                "cash_feasible_vectors",
                "distinct_total_levels",
                "duplicate_level_vectors",
                "controls",
                "alternatives",
                "variance_rejected",
                "group_growth_rejected",
                "admissible_alternatives",
            ):
                assert calculated[key] == summary[key] == p27prev[key], (
                    state["signal"],
                    key,
                )
            assert summary["complete"] and len(calculated["candidates"]) == len(
                expected["candidates"]
            )
            records = []
            for rank, candidate in enumerate(calculated["candidates"], 1):
                neg, neg_total, row, q0, variance, var0, gaps, _reserve, distance = (
                    candidate
                )
                old = expected["candidates"][rank - 1]
                assert (
                    rank == old["frontier_rank"]
                    and list(row) == old["candidate_lots"]
                    and list(q0) == old["control_lots"]
                    and -neg_total == old["total_cents"]
                )
                assert (
                    abs(variance - old["variance"]) < 1e-12
                    and abs(var0 - old["control_variance"]) < 1e-12
                    and distance == old["control_distance_cents"]
                )
                for tag in TAGS:
                    assert abs(gaps[tag] - old["design_mean_log_gaps"][tag]) < 1e-12
                r = robust(
                    ids,
                    marks,
                    limits,
                    fee,
                    subset_law,
                    row,
                    q0,
                    protocol["search"]["minimum_expected_usd"],
                )
                archived = old["robustness"]
                for key in (
                    "expected_k0_usd",
                    "worst_k1_usd",
                    "worst_removed_expected_usd",
                ):
                    assert abs(r[key] - archived[key]) < 1e-10
                assert (
                    r["worst_canceled_id"] == archived["worst_canceled_id"]
                    and r["passes_strict_guard"] == archived["passes_strict_guard"]
                )
                assert all(
                    abs(
                        r["per_name"][entry["security_id"]]
                        - entry["expected_delta_usd"]
                    )
                    < 1e-10
                    for entry in archived["per_name"]
                )
                records.append(
                    {
                        "rank": rank,
                        "total_cents": -neg_total,
                        "candidate": list(row),
                        "control": list(q0),
                        "relative_variance_reduction": -neg,
                        "gaps": gaps,
                        "robustness": r,
                    }
                )
            surviving = [
                row for row in records if row["robustness"]["passes_strict_guard"]
            ]
            assert len(surviving) == summary["robust_candidates"]
            if surviving:
                assert (
                    surviving[0]["candidate"] == summary["selected"]["candidate_lots"]
                )
            else:
                assert summary["selected"] is None
            switches = [
                tuple(
                    q - q0 for q, q0 in zip(r["candidate"], r["control"], strict=True)
                )
                for r in records
            ]
            if state["signal"] == "2021-03-31":
                assert (
                    len(switches) == 5
                    and len(set(switches)) == 1
                    and sum(x != 0 for x in switches[0]) == 4
                )
                assert len({r["total_cents"] for r in records}) == 5
            common_switch = (
                {k: v for k, v in zip(ids, switches[0], strict=True) if v}
                if switches
                else {}
            )
            out["states"][state["signal"]] = {
                "enumerated_vectors": calculated["enumerated_vectors"],
                "design_candidates": len(records),
                "robust_candidates": len(surviving),
                "candidates": records,
                "common_switch": common_switch,
                "selected_rank": surviving[0]["rank"] if surviving else None,
            }
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P32 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    r = robust(
        ["a", "b", "c"],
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
        and r["worst_canceled_id"] == "a"
    )
    assert not robust(["a"], [D(10)], [D(10)], D(0), np.array([[0.0]]), [1], [1], 1e-9)[
        "passes_strict_guard"
    ]
    print("synthetic cancellation and strict threshold passed")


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
