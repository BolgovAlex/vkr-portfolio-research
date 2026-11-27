"""Recalculate the same frozen draws whose original numerical solve failed."""

import argparse
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.optimize import OptimizeResult, linprog
from threadpoolctl import threadpool_limits

from tools.s09 import fixed_cohort_risk as original
from tools.stage_close.s03 import ROOT, file_info, load_json


ALLOCATION = original.ledger.gate.replay.allocation
MAX_STEPS = 200
INFEASIBLE_CANDIDATE = "Allocation violates cash, concentration, risky exposure or scenario gross limits"
MAX_REPAIR_VIOLATION = 10 * ALLOCATION.WEIGHT_TOLERANCE


def satisfies_constraints(weights, bounds, constraints):
    return (np.isfinite(weights).all() and (weights >= bounds.lb).all() and (weights <= bounds.ub).all()
            and (constraints.A @ weights <= constraints.ub + ALLOCATION.WEIGHT_TOLERANCE).all())


def frank_wolfe_quadratic(objective, start, bounds, constraints):
    if not np.isneginf(constraints.lb).all():
        raise ValueError("Expected the frozen allocation's upper inequalities")
    if not satisfies_constraints(start, bounds, constraints):
        raise ValueError("Frank-Wolfe requires a feasible start under the original tolerance")
    intervals = list(zip(np.broadcast_to(bounds.lb, start.shape), np.broadcast_to(bounds.ub, start.shape)))
    weights = start.copy()
    for iteration in range(MAX_STEPS + 1):
        _, gradient = objective(weights)
        vertex = linprog(gradient, A_ub=constraints.A, b_ub=constraints.ub, bounds=intervals,
                         method="highs", options=ALLOCATION.LINEAR_OPTIONS)
        if not vertex.success or not satisfies_constraints(vertex.x, bounds, constraints):
            raise RuntimeError(f"Frank-Wolfe linear minimization: {vertex.message}")
        direction = vertex.x - weights
        gap = max(0.0, float(-gradient @ direction))
        if gap <= ALLOCATION.OPTIMALITY_TOLERANCE or iteration == MAX_STEPS:
            return OptimizeResult(x=weights, nit=iteration, success=gap <= ALLOCATION.OPTIMALITY_TOLERANCE,
                                  message="Frank-Wolfe with exact quadratic step")
        _, vertex_gradient = objective(vertex.x)
        curvature = float((vertex_gradient - gradient) @ direction)
        step = np.clip(gap / curvature, 0.0, 1.0) if curvature > 0 else 1.0
        weights += step * direction


def restore_feasibility(initial, feasible, bounds, constraints):
    if not np.isneginf(constraints.lb).all():
        raise ValueError("Expected the frozen allocation's upper inequalities")
    clipped = np.clip(initial, bounds.lb, bounds.ub)
    violation = constraints.A @ clipped - constraints.ub
    reference = constraints.A @ feasible - constraints.ub
    box_error = float(np.max(np.abs(initial - clipped)))
    linear_error = float(max(0.0, np.max(violation)))
    if max(box_error, linear_error) > MAX_REPAIR_VIOLATION or (reference > 0).any():
        return initial, {"max_box_error": box_error, "max_linear_error": linear_error, "fraction": 0.0}
    over = violation > 0
    fraction = 0.0
    if over.any():
        fraction = min(1.0, float(np.max(violation[over] / (violation[over] - reference[over]))) + 1e-12)
    weights = (1 - fraction) * clipped + fraction * feasible
    return weights, {"max_box_error": box_error, "max_linear_error": linear_error, "fraction": fraction}


def replay_failure(index):
    solve, minimize = ALLOCATION.solve_allocation, ALLOCATION.minimize
    fitting = {}
    repairs = []

    def capture(objective, *args, **kwargs):
        solution = minimize(objective, *args, **kwargs)
        fitting["weights"] = solution.x.copy()
        return solution

    def recover(method, *args, **kwargs):
        tightened = ALLOCATION.minimize is not capture
        baseline = solve(method, *args, **kwargs)
        if method == "markowitz" and baseline.status == "infeasible" and baseline.message == INFEASIBLE_CANDIDATE:
            boundary = {}

            def restore_candidate(objective, start, **options):
                candidate, changed = restore_feasibility(fitting["weights"], start, options["bounds"],
                                                         options["constraints"])
                boundary.update(changed)
                return OptimizeResult(x=candidate, nit=0, message="Recheck rounding at allocation constraints")

            with patch.object(ALLOCATION, "minimize", restore_candidate):
                verified = solve(method, *args, **kwargs)
            repairs.append({"kind": "feasibility_rounding", **boundary, "original_gap": baseline.optimality_gap,
                            "recovered_gap": verified.optimality_gap, "accepted": verified.success})
            return verified
        if (method != "markowitz" or not tightened or baseline.status != "solver_failed"
                or baseline.optimality_gap is None or baseline.optimality_gap <= ALLOCATION.OPTIMALITY_TOLERANCE):
            return baseline

        def improve(objective, start, **options):
            bounds, constraints = options["bounds"], options["constraints"]
            candidate, _ = restore_feasibility(fitting["weights"], start, bounds, constraints)
            return frank_wolfe_quadratic(objective, candidate, bounds, constraints)

        with patch.object(ALLOCATION, "minimize", improve):
            verified = solve(method, *args, **kwargs)
        repairs.append({"kind": "frank_wolfe", "tighter_gap": baseline.optimality_gap, "recovered_gap": verified.optimality_gap,
                        "certificate_tolerance": ALLOCATION.OPTIMALITY_TOLERANCE,
                        "accepted": verified.success, "iterations": verified.iterations})
        return verified

    with patch.object(ALLOCATION, "minimize", capture), patch.object(ALLOCATION, "solve_allocation", recover):
        result = original.play(index)
    return {**result, "numerical_repairs": repairs}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("--original-summary", type=Path, required=True)
    parser.add_argument("--original-paths", type=Path, required=True)
    parser.add_argument("--recovered-paths", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.original_paths.resolve() == args.recovered_paths.resolve() or args.output.exists():
        parser.error("use separate directories and a new summary file")
    lock = load_json(args.lock)
    baseline = load_json(args.original_summary)
    assert baseline["status"] == "incomplete" and baseline["failures"]
    expected = ("markowitz allocation: solver_failed, Optimality gap",
                f"markowitz allocation: infeasible, {INFEASIBLE_CANDIDATE}")
    targets = {row["index"] for row in baseline["failures"] if any(error in row["error"] for error in expected)}
    assert targets
    refs = baseline["path_receipts"]
    assert [row["index"] for row in refs] == list(range(len(lock["draws"])))
    correction_code = file_info(Path(__file__))
    args.recovered_paths.mkdir(parents=True, exist_ok=True)
    records, repairs, receipts = [], [], []
    with threadpool_limits(1):
        original.initialize(lock)
        for entry in refs:
            index = entry["index"]
            name = f'{baseline["lock_id"]}-{index:04}.json'
            source = args.original_paths / name
            assert digest(source) == entry["sha256"]
            row = load_json(source)
            assert row["index"] == index and row["starts"] == lock["draws"][index]
            active_path = source
            if index in targets:
                assert row["status"] == "failed"
                active_path = args.recovered_paths / name
                if not active_path.exists():
                    fixed = replay_failure(index)
                    assert fixed["index"] == index and fixed["starts"] == row["starts"]
                    original.write_json(active_path, {**fixed, "original_sha256": entry["sha256"],
                                                        "correction_code": correction_code})
                fixed = load_json(active_path)
                assert fixed["index"] == index and fixed["starts"] == row["starts"]
                assert fixed["original_sha256"] == entry["sha256"] and fixed["correction_code"] == correction_code
                if fixed["status"] == "complete":
                    assert fixed["numerical_repairs"] and all(item["accepted"] for item in fixed["numerical_repairs"])
                repairs.append({"index": index, "original_error": row["error"], "original_sha256": entry["sha256"],
                                "recovered_sha256": digest(active_path), "status": fixed["status"],
                                "repairs": fixed["numerical_repairs"]})
                print(index + 1, fixed["status"], flush=True)
                row = fixed
            records.append(row)
            receipts.append({"index": index, "sha256": digest(active_path), "replayed": index in targets})
    summary = original.summarize(load_json(original.PROTOCOL), records)
    original.write_json(args.output, {**summary, "lock_id": baseline["lock_id"], "original_summary_sha256": digest(args.original_summary),
                                       "correction_code": correction_code, "recovery": repairs, "path_receipts": receipts})


if __name__ == "__main__":
    main()
