"""Run a SYNTHETIC mechanics demo; every numerical setting is illustrative.

No market archive is loaded. No profit objective, trading-model search or real
Kelly/Markowitz optimizer is implemented. Selection and validation use separate
SeedSequence children conditional on one fixed SYNTHETIC history library.
"""

import argparse
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import platform
import os
import sys
from time import perf_counter

import numpy as np
import scipy
from annual_risk import __version__

from annual_risk.engine import SimulationConfig, simulate_losses, simulate_path
from annual_risk.generation import stationary_bootstrap_paths, synthetic_joint_paths
from annual_risk.policies import BuyAndHold, CashOnly, ToyRidgePolicy
from annual_risk.risk import choose_candidate, empirical_var, summarize_risk


def fingerprint(array: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def source_fingerprints() -> dict:
    root = Path(__file__).resolve().parent
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted([*root.glob("*.py"), *(root / "annual_risk").glob("*.py")])
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("results"))
    parser.add_argument("--seed", type=int, default=20261113)
    parser.add_argument("--selection-paths", type=int, default=256)
    parser.add_argument("--validation-paths", type=int, default=1024)
    parser.add_argument("--benchmark-sizes", type=int, nargs="+", default=[100, 500, 2000])
    args = parser.parse_args()
    if min(args.selection_paths, args.validation_paths, *args.benchmark_sizes) < 1:
        parser.error("all path counts must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    source_at_start = source_fingerprints()

    # EXAMPLE VALUES ONLY, NOT approved thesis settings or recommendations.
    horizon = 252
    history_rows = 504
    month_steps = 21
    block_length = 8.0
    capital = 1000.0
    loss_limit = 80.0
    alpha = 0.90
    confidence = 0.95
    fee = 0.002
    grid = (0.0, 0.25, 0.5, 0.75, 1.0)
    ridge_penalty = 0.01
    mean = np.array([0.0002, 0.0001])
    sigmas = np.array([0.012, 0.014])
    covariance = np.outer(sigmas, sigmas) * np.array([[1.0, 0.6], [0.6, 1.0]])
    seeds = np.random.SeedSequence(args.seed).spawn(4)
    history = synthetic_joint_paths(1, history_rows, mean, covariance, seeds[0])[0]
    refitting = lambda: ToyRidgePolicy(month_steps, month_steps, ridge_penalty, refit=True)
    frozen = lambda: ToyRidgePolicy(month_steps, month_steps, ridge_penalty, refit=False)
    base_config = SimulationConfig(capital, 1.0, fee, month_steps)

    begin = perf_counter()
    selection_batch = stationary_bootstrap_paths(
        history, args.selection_paths, horizon, block_length, seeds[1],
    )
    selection_generation_seconds = perf_counter() - begin
    selection_losses = {}
    selection_rows = []
    for fraction in grid:
        begin = perf_counter()
        losses = simulate_losses(
            selection_batch.paths,
            config=replace(base_config, risky_fraction=fraction),
            strategy_factory=refitting,
            warmup_gross=history,
        )
        selection_losses[fraction] = losses
        selection_rows.append({
            "risky_fraction": fraction,
            "empirical_var": empirical_var(losses, alpha),
            "eligible_on_selection_only": bool(empirical_var(losses, alpha) <= loss_limit),
            "simulation_seconds": perf_counter() - begin,
        })
    chosen = choose_candidate(selection_losses, alpha, loss_limit)
    print(json.dumps({"selection_complete": True, "selected_fraction": chosen}), flush=True)

    # Freeze candidate BEFORE even generating validation paths. Validation is
    # diagnostic and never feeds back into this candidate choice or grid.
    begin = perf_counter()
    validation_batch = stationary_bootstrap_paths(
        history, args.validation_paths, horizon, block_length, seeds[2],
    )
    validation_generation_seconds = perf_counter() - begin
    validation_seconds = None
    validation_summary = None
    validation_losses = np.empty(0)
    trace = None
    if chosen is not None:
        begin = perf_counter()
        validation_losses = simulate_losses(
            validation_batch.paths,
            config=replace(base_config, risky_fraction=chosen),
            strategy_factory=refitting,
            warmup_gross=history,
        )
        validation_seconds = perf_counter() - begin
        validation_summary = summarize_risk(
            validation_losses, alpha, loss_limit, confidence,
        ).to_dict()
        trace = simulate_path(
            validation_batch.paths[0],
            config=replace(base_config, risky_fraction=chosen),
            strategy_factory=refitting,
            warmup_gross=history,
        )
        (args.out / "example_trace.json").write_text(
            json.dumps(asdict(trace), indent=2, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )
    print(json.dumps({"validation_complete": True, "validation": validation_summary}), flush=True)

    # Report differences between policies; do not collapse static and adaptive
    # outcomes into one distribution. All three see identical benchmark paths.
    benchmark_seeds = seeds[3].spawn(len(args.benchmark_sizes))
    benchmark_rows = []
    fixed_fraction = 0.75  # this timing choice is NOT selected on validation
    factories = (
        ("static_buy_and_hold", lambda: BuyAndHold((0.5, 0.5))),
        ("adaptive_frozen_toy_ridge", frozen),
        ("adaptive_refit_toy_ridge", refitting),
    )
    for n_paths, seed in zip(args.benchmark_sizes, benchmark_seeds):
        begin = perf_counter()
        batch = stationary_bootstrap_paths(history, n_paths, horizon, block_length, seed)
        generation_seconds = perf_counter() - begin
        for name, factory in factories:
            begin = perf_counter()
            losses = simulate_losses(
                batch.paths,
                config=replace(base_config, risky_fraction=fixed_fraction),
                strategy_factory=factory,
                warmup_gross=history,
            )
            seconds = perf_counter() - begin
            row = {
                "mode": name, "n_paths": n_paths, "n_days": horizon,
                "n_assets": 2, "risky_fraction": fixed_fraction,
                "generation_seconds_shared": generation_seconds,
                "simulation_seconds": seconds,
                "paths_per_second": n_paths / seconds,
                "empirical_var": empirical_var(losses, alpha),
            }
            benchmark_rows.append(row)
            print(json.dumps({"benchmark": row}), flush=True)

    cash_result = simulate_path(
        validation_batch.paths[0], config=replace(base_config, risky_fraction=0.0),
        strategy_factory=CashOnly, warmup_gross=history,
    )
    if source_fingerprints() != source_at_start:
        raise RuntimeError("source files changed during this run; do not attribute these timings to a mixed version")
    report = {
        "artifact": "synthetic technical annual-risk prototype",
        "all_parameters_are_demonstration_only": True,
        "environment": {
            "python": sys.version, "platform": platform.platform(),
            "machine": platform.machine(), "numpy": np.__version__, "scipy": scipy.__version__,
            "parallel_paths": False, "logical_cpu_count": os.cpu_count(),
            "prototype_version": __version__,
            "source_sha256": source_at_start,
            "source_unchanged_during_run": True,
        },
        "configuration": {
            "seed": args.seed, "initial_capital": capital, "horizon_steps": horizon,
            "calendar_model": "252 artificial trading days; monthly boundaries every 21 days",
            "synthetic_history_rows": history_rows,
            "independent_real_market_observations_used": 0,
            "assets": ["SYNTH_A", "SYNTH_B"],
            "mean_daily_log_returns": mean.tolist(),
            "daily_log_return_covariance": covariance.tolist(),
            "mean_block_length": block_length, "fee_rate_one_way": fee,
            "alpha": alpha, "loss_limit": loss_limit, "mc_confidence": confidence,
            "candidate_grid": grid, "ridge_penalty": ridge_penalty,
            "warmup_and_generator_library_fixed_at_origin": True,
            "real_Kelly_Markowitz_implemented": False,
            "corporate_events_implemented": False,
            "cash_interest": 0.0, "terminal_liquidation": True,
        },
        "random_streams": {
            "history_spawn_key": list(seeds[0].spawn_key),
            "selection_spawn_key": list(seeds[1].spawn_key),
            "validation_spawn_key": list(seeds[2].spawn_key),
            "benchmark_spawn_key": list(seeds[3].spawn_key),
            "selection_path_sha256": fingerprint(selection_batch.paths),
            "validation_path_sha256": fingerprint(validation_batch.paths),
            "note": "Independent PRNG children conditional on SAME fixed synthetic library; not new real history.",
        },
        "selection": {
            "n_paths": args.selection_paths,
            "generation_seconds": selection_generation_seconds,
            "candidates": selection_rows,
            "chosen_fraction": chosen,
            "rule": "largest point-estimate-feasible grid fraction; no global optimality claim",
            "fixed_before_validation": True,
        },
        "validation": {
            "n_paths": args.validation_paths,
            "generation_seconds": validation_generation_seconds,
            "simulation_seconds": validation_seconds,
            "summary": validation_summary,
            "policy_changed_after_validation": False,
            "failure_rule": "report unconfirmed; do not reselect on this validation sample",
        },
        "benchmarks": benchmark_rows,
        "cash_control": {"terminal_wealth": cash_result.terminal_wealth, "loss": cash_result.loss},
        "example_trace": {
            "file": "example_trace.json" if trace is not None else None,
            "successful_refits": sum(item["fitted"] for item in trace.policy_audit) if trace else 0,
            "decisions": len(trace.decisions) if trace else 0,
        },
    }
    np.savez_compressed(
        args.out / "simulation_losses.npz",
        candidate_fractions=np.array(grid),
        selection_losses=np.vstack([selection_losses[f] for f in grid]),
        validation_losses=validation_losses,
    )
    (args.out / "demo_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8",
    )
    print(f"Saved reproducible report to {args.out / 'demo_report.json'}", flush=True)


if __name__ == "__main__":
    main()
