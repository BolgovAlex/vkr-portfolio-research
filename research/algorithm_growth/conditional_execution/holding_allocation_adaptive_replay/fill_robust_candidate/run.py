"""Проектная устойчивость кандидатов P27 к общей отмене одной бумаги."""

import json
import math
from argparse import ArgumentParser
from decimal import Decimal as D
from decimal import localcontext
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from .. import policy
from .. import run as p19
from ..exact_search.run import list_orders
from ..marked_budget_frontier import run as p27
from ..marked_budget_frontier import search as frontier

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "d6a993ecde2fa2da283bb91f67dca9aa24cb342aa75a872f98b208411cc8a8e7"
ROBUST_THRESHOLD_USD = 1e-9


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
    parent, parent_implementation = p27.load_protocol()
    assert protocol["states"] == parent["states"]
    assert protocol["search"] == {
        "slack_pct": 2,
        "max_nodes": frontier.MAX_NODE_VISITS,
        "max_vectors": frontier.MAX_VECTORS,
        "max_target_cents": frontier.MAX_TARGET_CENTS,
        "max_names": frontier.MAX_NAMES,
        "max_support_shifts": frontier.MAX_SUPPORT_SHIFTS,
        "min_variance_drop": frontier.MIN_VARIANCE_IMPROVEMENT,
        "blocks": 1,
        "sessions": 21,
        "common_cancellations": 1,
        "minimum_expected_usd": ROBUST_THRESHOLD_USD,
    }
    independent = p19.second.checked_json(
        HERE.parent / "marked_budget_frontier/independent_result.json",
        protocol["inputs_sha256"]["marked_budget_frontier/independent_result.json"],
    )
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["marked_budget_frontier/result.json"]
    )
    assert independent["protocol_sha256"] == p27.PROTOCOL_SHA256
    return (
        protocol,
        parent,
        parent_implementation,
        None if body is None else sha256(body).hexdigest(),
    )


def robust_contributions(names, marks, limits, fee, law, lots, control):
    assert (
        law.ndim == 2
        and law.shape[1] == len(names)
        and len(names) == len(lots) == len(control)
    )
    means = np.mean(law, axis=0)
    rows = []
    for name, mark, limit, mean, q, q0 in zip(
        names, marks, limits, means, lots, control, strict=True
    ):
        cost = D(limit) * (1 + fee) - D(mark)
        value = (q - q0) * (float(D(mark)) * float(mean) - float(cost))
        rows.append(
            {
                "security_id": name,
                "candidate_lots": q,
                "control_lots": q0,
                "per_lot_expected_usd": float(mark) * float(mean) - float(cost),
                "expected_delta_usd": value,
            }
        )
    total = math.fsum(row["expected_delta_usd"] for row in rows)
    positive = sorted(
        (row for row in rows if row["expected_delta_usd"] > 0),
        key=lambda row: (-row["expected_delta_usd"], row["security_id"]),
    )
    witness = positive[0] if positive else None
    worst = total - (witness["expected_delta_usd"] if witness else 0.0)
    return {
        "expected_k0_usd": total,
        "worst_k1_usd": worst,
        "worst_canceled_id": None if witness is None else witness["security_id"],
        "worst_removed_expected_usd": 0.0
        if witness is None
        else witness["expected_delta_usd"],
        "passes_strict_guard": worst > ROBUST_THRESHOLD_USD,
        "per_name": rows,
    }


def enumerate_candidates(data, covariance, design_net, law, cash):
    n = len(data.names)
    small, large = p19.group.GROUPS
    groups = data.groups
    if (
        len(set(data.names)) != n
        or sorted(groups[small] + groups[large]) != list(range(n))
        or list(groups["all"]) != list(range(n))
    ):
        raise ValueError("Некорректные IDs или группы")
    if not 0 <= cash <= data.nav:
        raise ValueError("Некорректная расчетная касса")
    covariance = np.asarray(covariance, dtype=float)
    design_net = np.asarray(design_net, dtype=float)
    law = np.asarray(law, dtype=float)
    if (
        covariance.shape != (n, n)
        or design_net.shape != (768, n)
        or law.ndim != 2
        or law.shape[1] != n
    ):
        raise ValueError("Размерности сценариев не совпали")
    ids = sorted(range(n), key=data.names.__getitem__)
    names = [data.names[i] for i in ids]
    prices = [frontier._cents(data.marks[i]) for i in ids]
    caps = [int(data.lot_caps[i]) for i in ids]
    base = [int(q) for q in data.baseline]
    target = frontier._cents(data.budgets["all"])
    b1 = sum(base[i] * frontier._cents(data.marks[i]) for i in groups[small])
    b2 = sum(base[i] * frontier._cents(data.marks[i]) for i in groups[large])
    if (
        b1 + b2 != target
        or b1 != frontier._cents(data.budgets[small], False)
        or b2 != frontier._cents(data.budgets[large], False)
    ):
        raise ValueError("Бюджеты контроля не совпали")
    if any(q < 0 or q > int(cap) for q, cap in zip(base, data.lot_caps, strict=True)):
        raise ValueError("Контроль превышает поименные потолки")
    allowance = target * 2 // 100
    shifts = sum(
        min(cap, target // price) + 1 for cap, price in zip(caps, prices, strict=True)
    )
    summary = {
        "complete": False,
        "status": None,
        "target_cents": target,
        "allowance_cents": allowance,
        "visited_nodes": 0,
        "support_shifts": shifts,
        "enumerated_vectors": 0,
        "cash_rejected": 0,
        "cash_feasible_vectors": 0,
        "distinct_total_levels": 0,
        "duplicate_level_vectors": 0,
        "controls": 0,
        "alternatives": 0,
        "variance_rejected": 0,
        "group_growth_rejected": 0,
        "admissible_alternatives": 0,
        "robust_candidates": 0,
        "selected": None,
    }
    if n > frontier.MAX_NAMES:
        summary["status"] = "name_limit"
        return summary, []
    if target > frontier.MAX_TARGET_CENTS:
        summary["status"] = "target_limit"
        return summary, []
    if shifts > frontier.MAX_SUPPORT_SHIFTS:
        summary["status"] = "support_work_limit"
        return summary, []
    suffix = frontier.supports(prices, caps, target)
    sorted_base = tuple(base[i] for i in ids)
    small_set = set(groups[small])
    is_small = [i in small_set for i in ids]
    reserve_per_lot = [D(data.limits[i]) * (1 + data.fee) for i in ids]
    group_lo = (max(0, b1 - allowance), max(0, b2 - allowance))
    group_hi = (b1 + allowance, b2 + allowance)
    path, levels = [0] * n, {}

    def visit(index, remaining, s1, s2, reserve):
        if summary["visited_nodes"] >= frontier.MAX_NODE_VISITS:
            raise frontier.SearchLimit("node_limit")
        summary["visited_nodes"] += 1
        if s1 > group_hi[0] or s2 > group_hi[1]:
            return
        if index == n:
            if remaining or s1 < group_lo[0] or s2 < group_lo[1]:
                return
            if summary["enumerated_vectors"] >= frontier.MAX_VECTORS:
                raise frontier.SearchLimit("vector_limit")
            summary["enumerated_vectors"] += 1
            if reserve > cash:
                summary["cash_rejected"] += 1
                return
            summary["cash_feasible_vectors"] += 1
            total = s1 + s2
            vector = tuple(path)
            distance = sum(
                abs(q - old) * price
                for q, old, price in zip(vector, sorted_base, prices, strict=True)
            )
            bucket = levels.setdefault(total, {"vectors": [], "control": None})
            bucket["vectors"].append(vector)
            rank = (distance, vector)
            if bucket["control"] is None or rank < bucket["control"][0]:
                bucket["control"] = (rank, vector)
            return
        price = prices[index]
        for q in range(min(caps[index], remaining // price) + 1):
            rest = remaining - q * price
            if (suffix[index + 1] >> rest) & 1:
                path[index] = q
                value = q * price
                visit(
                    index + 1,
                    rest,
                    s1 + (value if is_small[index] else 0),
                    s2 + (0 if is_small[index] else value),
                    reserve + q * reserve_per_lot[index],
                )

    try:
        for total in range(target - allowance, target + 1):
            if (suffix[0] >> total) & 1:
                visit(0, total, 0, 0, D(0))
    except frontier.SearchLimit as exc:
        summary["status"] = str(exc)
        return summary, []
    summary["distinct_total_levels"] = len(levels)
    summary["duplicate_level_vectors"] = summary["cash_feasible_vectors"] - len(levels)
    summary["controls"] = len(levels)
    candidates = []
    columns = [data.names.index(name) for name in names]
    ordered_law = law[:, columns]
    ordered_marks = [data.marks[i] for i in ids]
    ordered_limits = [data.limits[i] for i in ids]
    for total, bucket in levels.items():
        vector0 = bucket["control"][1]
        control = [0] * n
        for idx, q in zip(ids, vector0, strict=True):
            control[idx] = q
        w0 = np.array(
            [
                float(F(q * mark) / F(D(total) / 100))
                for q, mark in zip(control, data.marks, strict=True)
            ]
        )
        var0 = float(w0 @ covariance @ w0)
        designs = {}
        for tag in p19.group.MASKS:
            cols = groups[tag]
            returns = design_net[:, cols]
            wealth = 1 + returns @ np.array(
                [float(F(control[i] * data.marks[i]) / F(data.nav)) for i in cols]
            )
            if not np.isfinite(wealth).all() or (wealth <= 0).any():
                raise ValueError("Некорректное богатство контроля")
            designs[tag] = (cols, returns, wealth)
        for vector in bucket["vectors"]:
            if vector == vector0:
                continue
            summary["alternatives"] += 1
            lots = [0] * n
            for idx, q in zip(ids, vector, strict=True):
                lots[idx] = q
            weights = np.array(
                [
                    float(F(q * mark) / F(D(total) / 100))
                    for q, mark in zip(lots, data.marks, strict=True)
                ]
            )
            variance = float(weights @ covariance @ weights)
            if (
                not np.isfinite(variance)
                or not variance < var0 - frontier.MIN_VARIANCE_IMPROVEMENT
            ):
                summary["variance_rejected"] += 1
                continue
            gaps = p19.group.design_gaps(
                lots,
                type(
                    "Matched",
                    (),
                    {"baseline": control, "marks": data.marks, "nav": data.nav},
                )(),
                designs,
            )
            if any(
                value is None or not np.isfinite(value) or value < 0
                for value in gaps.values()
            ):
                summary["group_growth_rejected"] += 1
                continue
            improvement = (var0 - variance) / var0
            robustness = robust_contributions(
                names,
                ordered_marks,
                ordered_limits,
                data.fee,
                ordered_law,
                list(vector),
                list(vector0),
            )
            group_budgets = {
                tag: {
                    "candidate": sum(
                        lots[i] * frontier._cents(data.marks[i]) for i in groups[tag]
                    ),
                    "control": sum(
                        control[i] * frontier._cents(data.marks[i]) for i in groups[tag]
                    ),
                }
                for tag in p19.group.GROUPS
            }
            reserves = {
                label: str(
                    sum(
                        (
                            D(q) * limit * (1 + data.fee)
                            for q, limit in zip(package, data.limits, strict=True)
                        ),
                        D(0),
                    )
                )
                for label, package in (("candidate", lots), ("control", control))
            }
            candidates.append(
                {
                    "rank_key": (-improvement, -total, vector),
                    "total_cents": total,
                    "candidate_lots": list(vector),
                    "control_lots": list(vector0),
                    "control_distance_cents": bucket["control"][0][0],
                    "group_budgets_cents": group_budgets,
                    "reserves_usd": reserves,
                    "variance": variance,
                    "control_variance": var0,
                    "relative_variance_reduction": improvement,
                    "design_mean_log_gaps": gaps,
                    "robustness": robustness,
                }
            )
    candidates.sort(key=lambda row: row["rank_key"])
    for i, row in enumerate(candidates):
        row["frontier_rank"] = i + 1
    summary["admissible_alternatives"] = len(candidates)
    survivors = [row for row in candidates if row["robustness"]["passes_strict_guard"]]
    summary["robust_candidates"] = len(survivors)
    summary["selected"] = survivors[0] if survivors else None
    summary["complete"] = True
    summary["status"] = "robust_candidate" if survivors else "no_robust_candidate"
    return summary, candidates


def check_state(state, source, previous):
    day = state["signal"]
    assert source["status"] == "complete"
    known = list_orders(source["books"]["group_repeat"]["execution"][day]["orders"])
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
        pairs, args, settings, scenario, retries = p27.inputs_for_state(state, source)
        assert scenario == source["scenarios"][day]
        prices, cash, fee = args[5], args[7], args[8]
        with patch.object(p19.GATE, "ORIGIN", min(pairs)):
            _, baseline, baseline_audit = policy.decide(*args, False, settings)
            assert baseline == known and baseline_audit["policy_status"] == "baseline"
            assert p19.order_summary(baseline, prices, fee)["buy_marked_usd"] == D(
                state["baseline_buy_marked_usd"]
            )

            def capture(data, fitted, covariance, design_net):
                captured["value"] = (data, covariance, design_net)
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
        names, _, full_law, *_ = args[1]
        law = full_law[:, [names.index(key) for key in data.names]]
        summary, candidates = enumerate_candidates(data, covariance, net, law, cash)
    archived = previous["states"][day]["diagnostic"]
    if summary["complete"]:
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
            assert summary[key] == archived[key], (key, summary[key], archived[key])
        expected = {
            "2021-03-31": (111, 101, 10, 5),
            "2021-05-28": (4, 4, 0, 0),
        }
        assert (
            tuple(
                summary[k]
                for k in (
                    "enumerated_vectors",
                    "distinct_total_levels",
                    "alternatives",
                    "admissible_alternatives",
                )
            )
            == expected[day]
        )
        top = archived["selected"]
        assert (not candidates) == (top is None)
        if top:
            sorted_indices = sorted(range(len(data.names)), key=data.names.__getitem__)
            best = candidates[0]
            assert best["candidate_lots"] == [
                top["alternative"]["lots"][i] for i in sorted_indices
            ]
            assert best["control_lots"] == [
                top["control"]["lots"][i] for i in sorted_indices
            ]
            assert best["total_cents"] == top["alternative"]["total_cents"]
            assert (
                best["variance"] == top["variance"]
                and best["control_variance"] == top["control_variance"]
            )
            assert best["design_mean_log_gaps"] == top["design_mean_log_gaps"]
    return {
        "signal": day,
        "scenario": scenario,
        "solver_retries": retries,
        "ids": sorted(data.names),
        "source_baseline_orders": baseline,
        "summary": summary,
        "candidates": candidates,
    }


def run():
    protocol, _, parent_implementation, implementation = verify_inputs(
        require_implementation=True
    )
    previous = p19.second.checked_json(
        HERE.parent / "marked_budget_frontier/result.json",
        protocol["inputs_sha256"]["marked_budget_frontier/result.json"],
    )
    results = {}
    for state in protocol["states"]:
        source = p19.second.checked_json(
            HERE.parent / state["source_result"],
            protocol["inputs_sha256"][state["source_result"]],
        )
        results[state["signal"]] = check_state(state, source, previous)
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "p27_protocol_sha256": p27.PROTOCOL_SHA256,
        "p27_implementation_sha256": parent_implementation,
        "status": "complete"
        if all(x["summary"]["complete"] for x in results.values())
        else "incomplete",
        "states": results,
        "scope": "Только проектные кандидаты, без независимого риска M05 и исполнения",
    }


def self_test():
    names = ["a", "b", "c"]
    law = np.array([[0.10, 0.20, -0.10], [0.10, 0.20, -0.10]])
    r = robust_contributions(
        names, [D(10)] * 3, [D(10)] * 3, D(0), law, [2, 1, 0], [1, 1, 1]
    )
    assert abs(r["expected_k0_usd"] - 2) < 1e-12 and abs(r["worst_k1_usd"] - 1) < 1e-12
    assert r["worst_canceled_id"] == "a" and r["passes_strict_guard"]
    z = robust_contributions(
        names, [D(10)] * 3, [D(10)] * 3, D(0), law, [1, 1, 1], [1, 1, 1]
    )
    assert z["worst_canceled_id"] is None and not z["passes_strict_guard"]
    print("synthetic: общая отмена, ожидаемая разница и строгий guard OK")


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
        protocol, _, _, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "states": [s["signal"] for s in protocol["states"]],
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
