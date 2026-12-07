"""Independent matched-nominal frontier using half-Cartesian enumeration."""

import argparse
import json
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
    assert all(Fraction(m) * 100 == p for m, p in zip(marks, prices, strict=True))
    target = sum(q * p for q, p in zip(base, prices, strict=True))
    slack = target * settings["slack_pct"] // 100
    b1 = sum(base[i] * prices[i] for i in groups[TAGS[0]])
    b2 = target - b1
    middle = n // 2
    assert n <= settings["max_names"] and target <= settings["max_target_cents"]
    half_sizes = [
        np.prod([c + 1 for c in caps[:middle]], dtype=object),
        np.prod([c + 1 for c in caps[middle:]], dtype=object),
    ]
    if max(half_sizes) > 2_000_000:
        raise RuntimeError("half_cartesian_limit")
    tail = []
    for row in product(*(range(c + 1) for c in caps[middle:])):
        total = sum(q * p for q, p in zip(row, prices[middle:], strict=True))
        if total <= target:
            tail.append((total, row))
    tail.sort()
    tail_totals = [x[0] for x in tail]
    levels = defaultdict(list)
    geometry = set()
    count = cash_rejected = 0
    for left in product(*(range(c + 1) for c in caps[:middle])):
        val = sum(q * p for q, p in zip(left, prices[:middle], strict=True))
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
                (D(q) * lim * (1 + fee) for q, lim in zip(row, limits, strict=True)),
                D(0),
            )
            if reserve > cash:
                cash_rejected += 1
                continue
            distance = sum(
                abs(q - old) * price
                for q, old, price in zip(row, base, prices, strict=True)
            )
            levels[total].append((distance, row, reserve))
    assert target in levels and min(levels[target], key=lambda r: (r[0], r[1]))[
        1
    ] == tuple(base)
    variance_rejected = growth_rejected = 0
    admissible = []
    candidates = []
    for total, rows in sorted(levels.items()):
        _, q0, _ = min(rows, key=lambda r: (r[0], r[1]))
        w0 = np.array(
            [
                float(Fraction(q * m) / Fraction(D(total) / 100))
                for q, m in zip(q0, marks, strict=True)
            ]
        )
        basevar = float(w0 @ cov @ w0)
        for distance, row, reserve in rows:
            if row == q0:
                continue
            w = np.array(
                [
                    float(Fraction(q * m) / Fraction(D(total) / 100))
                    for q, m in zip(row, marks, strict=True)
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
        "cartesian_half_sizes": [int(x) for x in half_sizes],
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
    proto_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(proto_raw)
    assert (
        sha256(proto_raw).hexdigest()
        == "af4d01c5df35e0d227d38c45def73e53e22926338e01a779b5442b1d82c1f4ec"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "5533b3ec3f82fd2e30d853a8303d8aeb75a8e68ae2f77ed40bfe27afd3ccc508"
    )
    assert (
        sha256((HERE / "search.py").read_bytes()).hexdigest()
        == "56429b025e5d263882b0fd4e647dffc63bc1b306efcbcc67520ee76eeb4a1539"
    )
    assert sha256(proto_raw).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    out = {
        "result_sha256": args.result_sha256,
        "protocol_sha256": result["protocol_sha256"],
        "states": {},
        "scope": "conditional fixed signal design and matched nominal; shared signal inputs; no candidate M05 or execution",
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
            _, args2, _parameters, _scenario, _retries = loader.inputs_for_state(
                state, source
            )
            (
                _gate,
                context,
                _profile,
                _config,
                _held,
                prices,
                nav,
                cash,
                fee,
                _band,
                _seed,
                native,
            ) = args2
            names, _history, law, _, _, design, _ = context
            buys = sorted(
                (key, int(q), D(limit)) for key, q, limit in native[1] if q > 0
            )
            ids = [k for k, _, _ in buys]
            marks = [prices[k] for k in ids]
            original = [q for _, q, _ in buys]
            limits = [lim for _, _, lim in buys]
            orders = source["books"]["group_repeat"]["execution"][state["signal"]][
                "orders"
            ]
            base_map = {
                row["security_id"]: int(D(row["lots"]))
                for row in orders
                if D(row["lots"]) > 0
            }
            assert set(base_map) <= set(ids)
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
            cols = [names.index(k) for k in ids]
            costs = [
                lim * (1 + fee) - mark for lim, mark in zip(limits, marks, strict=True)
            ]
            net = design[:, -1, :][:, cols] - np.array(
                [float(cost / mark) for cost, mark in zip(costs, marks, strict=True)]
            )
            cov = np.atleast_2d(np.cov(law[:, cols], rowvar=False, ddof=1))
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
            computed = calc(data, net, cov, cash, protocol["search"])
            expected = result["states"][state["signal"]]["diagnostic"]
            assert expected["complete"]
            for key in (
                "enumerated_vectors",
                "geometric_total_levels",
                "geometric_duplicate_level_vectors",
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
                assert computed[key] == expected[key], (
                    state["signal"],
                    key,
                    computed[key],
                    expected[key],
                )
            assert (
                computed["target_cents"] == expected["total_budget_cents"]
                and computed["allowance_cents"] == expected["allowance_cents"]
            )
            selected = computed.pop("selected")
            if selected:
                neg, neg_total, row, q0, variance, basevar, gaps, reserve, distance = (
                    selected
                )
                actual = expected["selected"]
                assert (
                    expected["status"] == "diagnostic_candidate"
                    and list(row) == actual["alternative"]["lots"]
                    and list(q0) == actual["control"]["lots"]
                )
                assert (
                    -neg_total
                    == actual["alternative"]["total_cents"]
                    == actual["control"]["total_cents"]
                )
                assert (
                    D(reserve) == D(actual["alternative"]["reserve_usd"])
                    and distance == actual["control_distance_cents"]
                )
                assert (
                    abs(variance - actual["variance"]) < 1e-12
                    and abs(basevar - actual["control_variance"]) < 1e-12
                    and abs(-neg - actual["relative_variance_reduction"]) < 1e-12
                )
                for tag in TAGS:
                    assert abs(gaps[tag] - actual["design_mean_log_gaps"][tag]) < 1e-12
                for package, label in ((row, "alternative"), (q0, "control")):
                    reserve_check = sum(
                        (
                            D(q) * limit * (1 + fee)
                            for q, limit in zip(package, limits, strict=True)
                        ),
                        D(0),
                    )
                    assert reserve_check == D(actual[label]["reserve_usd"]) <= cash
                    for tag in TAGS[:2]:
                        assert (
                            sum(package[i] * int(marks[i] * 100) for i in groups[tag])
                            == actual[label]["group_cents"][tag]
                        )
                    assert all(
                        0 <= q <= cap for q, cap in zip(package, caps, strict=True)
                    )
                computed["selected"] = {
                    "total_cents": -neg_total,
                    "alternative": list(row),
                    "control": list(q0),
                    "variance": variance,
                    "control_variance": basevar,
                    "relative_variance_reduction": -neg,
                    "gaps": gaps,
                    "reserve_usd": str(reserve),
                    "control_distance_cents": distance,
                }
            else:
                assert (
                    expected["status"] == "no_admissible_alternative"
                    and expected["selected"] is None
                )
                computed["selected"] = None
            assert result["states"][state["signal"]]["returned_orders_equal_baseline"]
            out["states"][state["signal"]] = computed
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P27 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    data = {
        "ids": ["a", "b"],
        "marks": [D(1), D(1)],
        "baseline": [1, 1],
        "caps": [2, 2],
        "limits": [D(1), D(1)],
        "nav": D(100),
        "fee": D(0),
        "groups": {"small_capacity": [0], "large_capacity": [1], "all": [0, 1]},
    }
    settings = {
        "slack_pct": 50,
        "max_names": 10,
        "max_target_cents": 1000,
        "max_vectors": 100,
        "min_variance_drop": 1e-15,
    }
    result = calc(data, np.zeros((2, 2)), np.eye(2), D(100), settings)
    assert (
        result["distinct_total_levels"] == 2
        and result["matched_levels"] == 2
        and result["enumerated_vectors"] == 5
    )
    print("synthetic matched-control enumeration passed")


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
