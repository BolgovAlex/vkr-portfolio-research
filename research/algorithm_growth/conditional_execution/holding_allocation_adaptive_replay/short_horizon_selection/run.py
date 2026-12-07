"""Диагностика кандидатов P32 без годового проектного veto."""

import json
from argparse import ArgumentParser
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from .. import policy
from .. import run as p19
from ..fill_robust_candidate import run as p32
from ..marked_budget_frontier import search as frontier

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "4107a117fa8fb80457af6eae7f9d55d70dccfd88f611a4b028623374dade0fae"


def verify_inputs(*, require_implementation):
    path = HERE / "implementation.json"
    body = path.read_bytes() if path.exists() else None
    if body is None:
        assert not require_implementation
    else:
        lock = json.loads(body)
        assert set(lock) == {"protocol.json", "run.py"}
        for name, digest in lock.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    parent, _, _, _ = p32.verify_inputs(require_implementation=True)
    assert protocol["states"] == [state["signal"] for state in parent["states"]]
    assert protocol["states"] == ["2021-03-31", "2021-05-28"]
    assert protocol["search"] == {
        "expected_lower_variance_pairs": {"2021-03-31": 8, "2021-05-28": 0},
        "expected_pairs_passing_annual_growth": {"2021-03-31": 5, "2021-05-28": 0},
        "sessions": 21,
        "common_cancellations": 1,
        "minimum_expected_usd": p32.ROBUST_THRESHOLD_USD,
    }
    return (
        protocol,
        parent["states"],
        None if body is None else sha256(body).hexdigest(),
    )


def expand(data, covariance, net, law, cash):
    """Сохранить истинный P10 gap, отключив только его veto при переборе P32."""
    original = p19.group.design_gaps
    recorded = {}

    def without_veto(lots, matched, designs):
        key = (tuple(lots), tuple(matched.baseline))
        assert key not in recorded
        actual = original(lots, matched, designs)
        recorded[key] = actual
        return {tag: 0.0 for tag in p19.group.MASKS}

    with patch.object(p19.group, "design_gaps", without_veto):
        summary, candidates = p32.enumerate_candidates(data, covariance, net, law, cash)
    if not summary["complete"]:
        return summary, []
    indices = sorted(range(len(data.names)), key=data.names.__getitem__)
    for candidate in candidates:
        lots = [0] * len(indices)
        control = [0] * len(indices)
        for i, value, reference in zip(
            indices, candidate["candidate_lots"], candidate["control_lots"], strict=True
        ):
            lots[i], control[i] = value, reference
        gaps = {
            tag: None if value is None or not np.isfinite(value) else float(value)
            for tag, value in recorded[(tuple(lots), tuple(control))].items()
        }
        candidate["design_mean_log_gaps"] = gaps
        candidate["lot_differences"] = [
            {
                "security_id": data.names[i],
                "candidate_minus_control_lots": lots[i] - control[i],
            }
            for i in indices
            if lots[i] != control[i]
        ]
        candidate["annual_failing_masks"] = [
            tag for tag, value in gaps.items() if value is None or value < 0
        ]
        candidate["annual_growth_pass"] = all(
            value is not None and np.isfinite(value) and value >= 0
            for value in gaps.values()
        )
        candidate["actual_annual_growth_used_for_selection"] = False
    assert len(recorded) == len(candidates)
    return summary, candidates


def compare_previous(day, summary, candidates, previous):
    saved = previous["states"][day]
    old_summary = saved["summary"]
    assert summary["complete"] and old_summary["complete"]
    for key in (
        "target_cents",
        "allowance_cents",
        "visited_nodes",
        "support_shifts",
        "enumerated_vectors",
        "cash_rejected",
        "cash_feasible_vectors",
        "distinct_total_levels",
        "duplicate_level_vectors",
        "controls",
        "alternatives",
        "variance_rejected",
    ):
        assert summary[key] == old_summary[key], key
    kept = [row for row in candidates if row["annual_growth_pass"]]
    rejected = [row for row in candidates if not row["annual_growth_pass"]]
    assert (
        len(kept) == old_summary["admissible_alternatives"] == len(saved["candidates"])
    )
    assert len(rejected) == old_summary["group_growth_rejected"]
    assert summary["group_growth_rejected"] == 0 and summary[
        "admissible_alternatives"
    ] == len(candidates)
    for row, original in zip(kept, saved["candidates"], strict=True):
        for key in (
            "total_cents",
            "candidate_lots",
            "control_lots",
            "control_distance_cents",
            "group_budgets_cents",
            "reserves_usd",
            "variance",
            "control_variance",
            "relative_variance_reduction",
            "design_mean_log_gaps",
            "robustness",
        ):
            assert p19.settlement.plain(row[key]) == original[key], key
        row["prior_p32_rank"] = original["frontier_rank"]
        assert p19.settlement.plain(row["rank_key"]) == original["rank_key"]
    assert (
        sum(row["robustness"]["passes_strict_guard"] for row in kept)
        == old_summary["robust_candidates"]
    )
    expected = {
        "2021-03-31": (111, 101, 10, 2, 3, 5, 8),
        "2021-05-28": (4, 4, 0, 0, 0, 0, 0),
    }
    actual = (
        summary["enumerated_vectors"],
        summary["distinct_total_levels"],
        summary["alternatives"],
        summary["variance_rejected"],
        len(rejected),
        len(kept),
        len(candidates),
    )
    assert actual == expected[day]
    unique = {
        tuple(
            a - b
            for a, b in zip(row["candidate_lots"], row["control_lots"], strict=True)
        )
        for row in kept
    }
    assert len(unique) == (1 if day == "2021-03-31" else 0)
    survivors = [row for row in candidates if row["robustness"]["passes_strict_guard"]]
    return {
        "variance_eligible": len(candidates),
        "annual_pass": len(kept),
        "annual_rejected": len(rejected),
        "previous_unique_economic_switches": len(unique),
        "robust_candidates": len(survivors),
        "selected": survivors[0] if survivors else None,
        "status": "diagnostic_candidate" if survivors else "no_robust_candidate",
    }


def check_state(state, source, previous):
    day = state["signal"]
    assert source["status"] == "complete"
    known = p32.list_orders(source["books"]["group_repeat"]["execution"][day]["orders"])
    captured = {}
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
        pairs, args, settings, scenario, retries = p32.p27.inputs_for_state(
            state, source
        )
        assert (
            scenario == source["scenarios"][day] == previous["states"][day]["scenario"]
        )
        prices, cash, fee = args[5], args[7], args[8]
        with patch.object(p19.GATE, "ORIGIN", min(pairs)):
            _, baseline, baseline_audit = policy.decide(*args, False, settings)
            assert baseline == known and baseline_audit["policy_status"] == "baseline"
            assert p19.order_summary(baseline, prices, fee)["buy_marked_usd"] == D(
                state["baseline_buy_marked_usd"]
            )

            def capture(data, fitted, covariance, design_net):
                captured["value"] = data, covariance, design_net
                return list(data.baseline), {"status": "captured"}

            with patch.multiple(
                p19.group, group_mixtures=frontier.group_mixtures, choose_pairs=capture
            ):
                _, returned, audit = policy.decide(*args, True, settings)
            assert (
                returned == baseline
                and audit["policy_status"] == "baseline"
                and "value" in captured
            )
        data, covariance, net = captured["value"]
        roster, _, full_law, *_ = args[1]
        law = full_law[:, [roster.index(key) for key in data.names]]
        old_summary, old_candidates = p32.enumerate_candidates(
            data, covariance, net, law, cash
        )
        assert old_summary["complete"]
        assert p19.settlement.plain(old_summary) == previous["states"][day]["summary"]
        assert (
            p19.settlement.plain(old_candidates)
            == previous["states"][day]["candidates"]
        )
        summary, candidates = expand(data, covariance, net, law, cash)
    if not summary["complete"]:
        return {
            "signal": day,
            "status": "incomplete",
            "reason": summary["status"],
            "summary": summary,
            "candidates": [],
        }
    comparison = compare_previous(day, summary, candidates, previous)
    return {
        "signal": day,
        "scenario": scenario,
        "solver_retries": retries,
        "ids": sorted(data.names),
        "source_baseline_orders": baseline,
        "summary": summary,
        "comparison": comparison,
        "candidates": candidates,
    }


def run():
    protocol, states, implementation = verify_inputs(require_implementation=True)
    previous = p19.second.checked_json(
        HERE.parent / "fill_robust_candidate/result.json",
        protocol["inputs_sha256"]["fill_robust_candidate/result.json"],
    )
    assert (
        previous["protocol_sha256"] == p32.PROTOCOL_SHA256
        and previous["status"] == "complete"
    )
    results = {}
    for state in states:
        source = p19.second.checked_json(
            HERE.parent / state["source_result"],
            protocol["inputs_sha256"][state["source_result"]],
        )
        results[state["signal"]] = check_state(state, source, previous)
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "status": "complete"
        if all(row.get("status") != "incomplete" for row in results.values())
        else "incomplete",
        "states": results,
        "scope": "Один условный блок, старые бюджеты и касса, годовые design gaps только для диагностики, без M05 и исполнения кандидатов",
    }


def self_test():
    from types import SimpleNamespace

    x = SimpleNamespace(
        names=list("ABCD"),
        marks=[D(1)] * 4,
        limits=[D(1)] * 4,
        lot_caps=[3, 2, 3, 2],
        baseline=[2] * 4,
        nav=D(100),
        fee=D(0),
        groups={
            "small_capacity": [1, 0],
            "large_capacity": [3, 2],
            "all": [0, 1, 2, 3],
        },
        budgets={"small_capacity": D(4), "large_capacity": D(4), "all": D(8)},
    )
    cov = np.diag([1.0, 9.0, 1.0, 9.0])
    net = np.tile(np.array([-0.2, 0.2, -0.2, 0.2]), (768, 1))
    law = np.tile(np.array([0.2, -0.1, 0.2, -0.1]), (30, 1))
    original, accepted = p32.enumerate_candidates(x, cov, net, law, D(100))
    expanded, rows = expand(x, cov, net, law, D(100))
    assert expanded["complete"] and len(rows) >= len(accepted)
    assert sum(row["annual_growth_pass"] for row in rows) == len(accepted)
    assert (
        expanded["group_growth_rejected"] == 0
        and expanded["variance_rejected"] == original["variance_rejected"]
    )
    assert any(not row["annual_growth_pass"] for row in rows)
    print("synthetic: чистое снятие годового veto и сохранение настоящих gaps OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.preflight:
        protocol, _, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "states": protocol["states"],
                    "implementation_sha256": implementation,
                }
            )
        )
        return
    result = run()
    body = (
        json.dumps(
            p19.settlement.plain(result), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == body
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()
