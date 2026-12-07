"""Independent meet-in-the-middle enumeration and paired-log P25 verification."""

import argparse
import json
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
PERCENTAGES = (0, 1, 2, 5, 10, 100)


def enumerate_vectors(prices, caps, target, limit=200000):
    """Enumerate by independent Cartesian half-products joined on exact total."""
    mid = len(prices) // 2
    sizes = [
        np.prod([caps[i] + 1 for i in r], dtype=object)
        for r in (range(mid), range(mid, len(prices)))
    ]
    if max(sizes, default=0) > 2_000_000:
        raise RuntimeError("half_cartesian_limit")
    right = defaultdict(list)
    for row in product(*(range(c + 1) for c in caps[mid:])):
        value = sum(q * p for q, p in zip(row, prices[mid:], strict=True))
        if value <= target:
            right[value].append(row)
    result = []
    for left in product(*(range(c + 1) for c in caps[:mid])):
        val = sum(q * p for q, p in zip(left, prices[:mid], strict=True))
        for suffix in right.get(target - val, ()):
            result.append(left + suffix)
            if len(result) > limit:
                raise RuntimeError("vector_limit")
    return result


def pair_gap(returns, old_weights, delta):
    wealth = 1 + returns @ old_weights
    change = returns @ delta
    end = wealth + change
    if not np.isfinite(end).all() or (end <= 0).any():
        return None
    relative = change / wealth
    values = np.log(end) - np.log(wealth)
    near = np.abs(relative) < 0.5
    values[near] = np.log1p(relative[near])
    return float(values.mean())


def calculate(data, net, cov, cash, settings):
    ids = data["ids"]
    marks = data["marks"]
    baseline = data["baseline"]
    caps = data["caps"]
    limits = data["limits"]
    groups = data["groups"]
    nav = data["nav"]
    fee = data["fee"]
    target = data["target"]
    assert (
        ids == sorted(ids)
        and len(ids) == len(set(ids))
        and sum(q * int(m * 100) for q, m in zip(baseline, marks, strict=True))
        == target
    )
    prices = [int(m * 100) for m in marks]
    assert all(Fraction(m) * 100 == p for m, p in zip(marks, prices, strict=True))
    vectors = enumerate_vectors(prices, caps, target, settings["max_feasible_vectors"])
    small = groups[TAGS[0]]
    base_small = sum(baseline[i] * prices[i] for i in small)
    limits_c = {p: target * p // 100 for p in PERCENTAGES}
    counters = {
        str(p): {
            "limit_cents": limits_c[p],
            "exact_total": 0,
            "distinct": 0,
            "design_pass": 0,
            "variance_pass": 0,
            "cash_pass": 0,
            "all_pass": 0,
        }
        for p in PERCENTAGES
    }
    reference_weights = np.array(
        [
            float(D(q) * m / (D(target) / 100))
            for q, m in zip(baseline, marks, strict=True)
        ]
    )
    baseline_variance = float(reference_weights @ cov @ reference_weights)
    designs = {}
    for tag in TAGS:
        cols = groups[tag]
        returns = net[:, cols]
        old = np.array([float(D(baseline[i]) * marks[i] / nav) for i in cols])
        designs[tag] = (cols, returns, old)
    min_transfer = None
    qualified = []
    alternatives = []
    for row in vectors:
        signed = sum(row[i] * prices[i] for i in small) - base_small
        transfer = abs(signed)
        if transfer:
            min_transfer = (
                transfer if min_transfer is None else min(min_transfer, transfer)
            )
        gaps = {}
        for tag, (cols, returns, old) in designs.items():
            change = np.array(
                [
                    float(Fraction((row[i] - baseline[i]) * marks[i]) / Fraction(nav))
                    for i in cols
                ]
            )
            gaps[tag] = pair_gap(returns, old, change)
        design_ok = all(
            x is not None and np.isfinite(x) and x >= 0 for x in gaps.values()
        )
        weights = np.array(
            [
                float(D(q) * m / (D(target) / 100))
                for q, m in zip(row, marks, strict=True)
            ]
        )
        variance = float(weights @ cov @ weights)
        var_ok = (
            np.isfinite(variance)
            and variance < baseline_variance - settings["min_variance_drop"]
        )
        reserve = sum(
            (D(q) * lim * (1 + fee) for q, lim in zip(row, limits, strict=True)), D(0)
        )
        cash_ok = reserve <= cash
        distinct = tuple(row) != tuple(baseline)
        joint = distinct and design_ok and var_ok and cash_ok
        for percent in PERCENTAGES:
            if transfer <= limits_c[percent]:
                c = counters[str(percent)]
                c["exact_total"] += 1
                c["distinct"] += int(distinct)
                c["design_pass"] += int(design_ok)
                c["variance_pass"] += int(var_ok)
                c["cash_pass"] += int(cash_ok)
                c["all_pass"] += int(joint)
        if distinct:
            alternatives.append(
                {
                    "lots": list(row),
                    "small_transfer_cents": signed,
                    "absolute_transfer_cents": transfer,
                    "gaps": gaps,
                    "variance": variance,
                    "variance_drop": baseline_variance - variance,
                    "reserve_usd": str(reserve),
                    "design_pass": design_ok,
                    "variance_pass": bool(var_ok),
                    "cash_pass": cash_ok,
                }
            )
        if joint and transfer <= limits_c[2]:
            qualified.append((variance, tuple(row), gaps, signed, str(reserve)))
    qualified.sort(key=lambda r: (r[0], r[1]))
    return {
        "enumerated": len(vectors),
        "min_nonzero_transfer_cents": min_transfer,
        "thresholds": counters,
        "baseline_variance": baseline_variance,
        "selected": qualified[0] if qualified else None,
        "qualifying_candidates": len(qualified),
        "alternatives": alternatives,
        "cartesian_half_sizes": [
            int(np.prod([caps[i] + 1 for i in r], dtype=object))
            for r in (range(len(ids) // 2), range(len(ids) // 2, len(ids)))
        ],
    }


def archive_check(args):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        policy,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
        run as p19,
    )
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.exact_group_slack import (
        run as source_loader,
    )

    source_raw = (HERE / "result.json").read_bytes()
    assert sha256(source_raw).hexdigest() == args.result_sha256
    result = json.loads(source_raw)
    protocol_raw = (HERE / "protocol.json").read_bytes()
    protocol = json.loads(protocol_raw)
    assert (
        sha256(protocol_raw).hexdigest()
        == "5d7eb184cab25bebf57f2918336a6ea366083b991a007ec5fa843088d8a13d96"
    )
    assert (
        sha256((HERE / "run.py").read_bytes()).hexdigest()
        == "7bd61a88b7f781458879bf2d011c4cd5fe1dc6dd2a8e4aee155824bfcf556fc9"
    )
    assert (
        sha256((HERE / "search.py").read_bytes()).hexdigest()
        == "289de688e7392e7b54f4f3566b6da046d20f9e28a061e655938c0156d5173f71"
    )
    assert sha256(protocol_raw).hexdigest() == result["protocol_sha256"]
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    previous = json.loads((HERE.parent / "exact_replay/result.json").read_bytes())
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.multiple(
            p19.GATE,
            ORIGIN=__import__("datetime").date(2021, 2, 26),
            independent_assess=p19.cash_prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        state, parameters, _scenarios, _retries = source_loader.signal_inputs(
            protocol, previous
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
        ) = state
        names, _history, law, _, _, design, _ = context
        buys = sorted((key, int(q), D(lim)) for key, q, lim in native[1] if q > 0)
        ids = [k for k, _, _ in buys]
        marks = [prices[k] for k in ids]
        original = [q for _, q, _ in buys]
        limits = [lim for _, _, lim in buys]
        assert len(ids) == 16 and len(set(ids)) == len(ids)
        book = previous["books"]["group_repeat"]
        batch = book["execution"][protocol["state"]["signal"]]["orders"]
        _, baseline_orders, baseline_audit = policy.decide(*state, False, parameters)
        assert [[k, str(q), str(lim)] for k, q, lim in baseline_orders] == result[
            "baseline_orders"
        ]
        assert (
            baseline_audit["independent_candidate_before_fallback"]
            == result["baseline_risk"]
        )
        baseline_map = {
            r["security_id"]: int(r["lots"]) for r in batch if D(r["lots"]) > 0
        }
        baseline = [baseline_map.get(k, 0) for k in ids]
        assert set(baseline_map) <= set(ids)
        maximum = max(q * m for q, m in zip(baseline, marks, strict=True))
        caps = [min(q, int(maximum // m)) for q, m in zip(original, marks, strict=True)]
        ranked = sorted(range(len(ids)), key=lambda i: (marks[i] * original[i], ids[i]))
        half = len(ids) // 2
        groups = {
            TAGS[0]: ranked[:half],
            TAGS[1]: ranked[half:],
            "all": list(range(len(ids))),
        }
        target = sum(q * int(m * 100) for q, m in zip(baseline, marks, strict=True))
        assert target == 36252
        cols = [names.index(k) for k in ids]
        subset_law = law[:, cols]
        costs = [
            lim * (1 + fee) - mark for lim, mark in zip(limits, marks, strict=True)
        ]
        net = design[:, -1, :][:, cols] - np.array(
            [float(cost / mark) for cost, mark in zip(costs, marks, strict=True)]
        )
        cov = np.atleast_2d(np.cov(subset_law, rowvar=False, ddof=1))
        data = {
            "ids": ids,
            "marks": marks,
            "baseline": baseline,
            "caps": caps,
            "limits": limits,
            "groups": groups,
            "nav": nav,
            "fee": fee,
            "target": target,
        }
        calc = calculate(data, net, cov, cash, protocol["search"])
        report = result["group_slack"]
        assert (
            report["complete"]
            and calc["enumerated"] == report["enumerated"] == report["processed"]
        )
        assert (
            calc["min_nonzero_transfer_cents"] == report["min_nonzero_transfer_cents"]
        )
        assert calc["thresholds"] == report["thresholds"]
        assert calc["thresholds"]["2"]["limit_cents"] == 725
        assert abs(calc["baseline_variance"] - report["baseline_variance"]) < 1e-12
        selected = calc["selected"]
        if selected:
            variance, lots, gaps, signed, reserve = selected
            assert (
                report["status"] == "distinct_package"
                and list(lots) == report["selected_lots"]
            )
            assert signed == report["selected"]["small_transfer_cents"] and D(
                reserve
            ) == D(report["selected"]["reserve_usd"])
            assert abs(variance - report["variance"]) < 1e-12
            for tag, value in gaps.items():
                assert abs(value - report["design_mean_log_gaps"][tag]) < 1e-12
            with patch.multiple(
                p19.group,
                group_mixtures=lambda *a: None,
                choose_pairs=lambda *a: (
                    list(lots),
                    {"status": "oracle_fixed_selection"},
                ),
            ):
                _, orders, audit = policy.decide(*state, True, parameters)
            assert (
                audit["policy_status"] == result["policy_status"]
                and audit["independent_candidate_before_fallback"]
                == result["returned_book_risk"]
            )
            assert [[k, str(q), str(lim)] for k, q, lim in orders] == result[
                "result_orders"
            ]
        else:
            assert report["status"] == "no_admissible_lower_variance_within_2_percent"
            assert (
                result["policy_status"] == "baseline"
                and result["result_orders"] == result["baseline_orders"]
            )
            assert result["returned_book_risk"] == result["baseline_risk"]
        out = {
            "result_sha256": args.result_sha256,
            "protocol_sha256": result["protocol_sha256"],
            "enumerated": calc["enumerated"],
            "min_nonzero_transfer_cents": calc["min_nonzero_transfer_cents"],
            "thresholds": calc["thresholds"],
            "baseline_variance": calc["baseline_variance"],
            "selected": None
            if selected is None
            else {
                "variance": selected[0],
                "lots": list(selected[1]),
                "gaps": selected[2],
                "small_transfer_cents": selected[3],
                "reserve_usd": selected[4],
            },
            "qualifying_candidates": calc["qualifying_candidates"],
            "alternatives": calc["alternatives"],
            "cartesian_half_sizes": calc["cartesian_half_sizes"],
            "shared_gate_baseline_reproduced": True,
            "shared_gate_candidate_evaluated": selected is not None,
            "scope": "fixed signal conditional 768 scenarios; independent enumeration and growth, shared loader and M05 gate",
        }
    payload = (json.dumps(out, ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
        print("independent P25 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


def self_test():
    assert enumerate_vectors([2, 3, 5], [3, 2, 1], 6) == [(0, 2, 0), (3, 0, 0)]
    assert pair_gap(np.zeros((2, 1)), np.array([0.0]), np.array([0.0])) == 0
    print("synthetic Cartesian join and paired log passed")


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
        parser.error("frozen result SHA and explicit GO required")
    archive_check(args)


if __name__ == "__main__":
    main()
