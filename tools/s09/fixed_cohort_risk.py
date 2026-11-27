"""Run the frozen paired annual experiment on the 268-issue development cohort."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from decimal import Decimal
from hashlib import sha256
from importlib.metadata import version
import json
from multiprocessing import get_context
from pathlib import Path
import platform
import tempfile
from unittest.mock import patch

import numpy as np
from scipy.stats import beta, binom
from threadpoolctl import threadpool_limits

from tools.data_foundation import s04_close_paths
from tools.s08 import risk
from tools.s09 import m05_broad_feedback as wide
from tools.s09 import m05_policy_year as ledger
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / "research/completion/m05_fixed_cohort_holdout"
PROTOCOL = OUT / "protocol.json"
CONTEXT = None


def write_json(path, data):
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temp = Path(directory) / path.name
        temp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        temp.replace(path)


def setup():
    plan = load_json(PROTOCOL)
    rules = load_json(ledger.PROTOCOL)
    settings, config, scenario_rules, gate = ledger.execution_settings(rules)
    assert config["max_equity_fraction"] == plan["equity_caps"]["source_80"]
    assert Decimal(settings["initial_capital_usd"]) == plan["capital_usd"]
    assert config["fee_bps_per_trade_side"] == plan["fee_bps_per_side"]
    assert config["profiles"][plan["profile"]]["var_confidence"] == plan["alpha"]
    assert (config["profiles"][plan["profile"]]["annual_loss_limit"] * plan["capital_usd"]
            == plan["loss_limit_usd"])
    source = wide.load_source(plan, settings, scenario_rules)
    assert len(source.events) == plan["cash_events"]
    width, = plan["block_widths"]
    starts = source.block_starts(width)
    horizon = plan["horizon_sessions"]
    assert len(starts) == plan["archival_starts"] and horizon == rules["horizon"] and horizon % width == 0
    dates = ledger.exchange_dates(source.origin, horizon, max(rules["settlement_sessions"],
                                                              *(event.pay_lag for event in source.events)))
    replay = ledger.gate.replay
    joint = replay.joint
    modules = (wide, wide.market, wide.audit, ledger, ledger.gate, ledger.gate.released, ledger.development,
               replay, replay.ENGINE, replay.ENGINE.ledger, s04_close_paths, replay.s06_paths,
               replay.s06_scenarios, replay.allocation, joint, joint.verifier, joint.stock, joint.aph,
               joint.funds, risk)
    draws = np.random.default_rng(plan["draw_seed"]).choice(starts, size=(plan["draws"], horizon // width))
    lock = {
        "plan": file_info(PROTOCOL),
        "source": list(source.receipts),
        "code": [file_info(Path(__file__)), *(file_info(Path(module.__file__)) for module in modules)],
        "runtime": {"python": platform.python_version(),
                    **{name: version(name) for name in ("numpy", "scipy", "pandas", "pyarrow", "threadpoolctl")}},
        "archival_starts": list(map(int, starts)),
        "draws": draws.tolist(),
        "history_sha256": sha256(source.history.tobytes()).hexdigest(),
        "nominal_prices_sha256": sha256(source.prices.tobytes()).hexdigest(),
    }
    return plan, rules, (settings, config, scenario_rules, gate), source, dates, width, lock


def initialize(expected):
    global CONTEXT
    CONTEXT = setup()
    if CONTEXT[-1] != expected:
        raise ValueError("Frozen scenario or source version differs")


def play(index):
    plan, rules, (settings, config, scenario_rules, gate), source, dates, width, lock = CONTEXT
    starts = lock["draws"][index]
    result = {"index": index, "starts": starts, "cases": {}}
    try:
        scenario = ledger.draw_scenario(source, starts, width, dates)
        original_play = ledger.play_path

        def paired_play(*args):
            return original_play(*args, methods=tuple(plan["methods"]), profiles=(plan["profile"],))

        for tag, cap in plan["equity_caps"].items():
            retries = []
            arguments = settings, {**config, "max_equity_fraction": cap}, scenario_rules, gate
            with patch.object(ledger, "play_path", paired_play):
                pairs = wide.play_wide(source, scenario, dates, rules, arguments, retries)[plan["profile"]]
            result["cases"][tag] = {"methods": pairs, "solver_retries": retries}
            for method, case in pairs.items():
                nav = np.asarray(case["nav_usd"], dtype=float)
                if (not case["completed"] or len(nav) != plan["horizon_sessions"] + 1
                        or not np.isfinite(nav).all() or (nav <= 0).any()
                        or Decimal(case["max_independent_nav_error_usd"]) != 0):
                    raise ValueError(f"Incomplete or unbalanced path for {tag}/{method}")
        result["status"] = "complete"
    except Exception as error:
        result.update(status="failed", error=f"{type(error).__name__}: {error}")
    return result


def summarize(plan, records):
    assert [row["index"] for row in records] == list(range(plan["draws"]))
    failures = [{"index": row["index"], "error": row["error"]} for row in records if row["status"] != "complete"]
    if failures:
        return {"status": "incomplete", "failures": failures}
    count, capital = len(records), plan["capital_usd"]
    alpha, limit = plan["alpha"], plan["loss_limit_usd"]
    configurations = [(tag, method) for tag in plan["equity_caps"] for method in plan["methods"]]
    confidence = 1 - (1 - plan["joint_confidence"]) / len(configurations)
    upper_rank = int(binom.ppf(confidence, count, alpha)) + 1
    bounds, logs, losses = {}, {}, {}
    for tag, name in configurations:
        cases = [row["cases"][tag]["methods"][name] for row in records]
        nav = np.asarray([case["nav_usd"] for case in cases], dtype=float)
        key = f"{tag}/{name}"
        losses[key] = loss = capital - nav[:, -1]
        logs[key] = np.log(nav[:, -1] / capital)
        exceed = int(np.count_nonzero(loss > limit))
        probability = float(beta.ppf(confidence, exceed + 1, count - exceed)) if exceed != count else 1.0
        upper = risk.quantile_bounds(loss, alpha, confidence).upper_one_sided
        confirmed = upper <= limit
        assert (probability <= 1 - alpha) == confirmed
        drawdown = (1 - nav / np.maximum.accumulate(nav, axis=1)).max(axis=1)
        refusals = Counter()
        for case in cases:
            refusals.update(case["refusals"])
        bounds[key] = {"confirmed": confirmed, "var_usd": risk.empirical_var(loss, alpha),
                       "es_usd": risk.expected_shortfall(loss, alpha),
                       "upper_var_usd": upper if np.isfinite(upper) else None,
                       "strict_exceedances": exceed, "upper_exceedance_probability": probability,
                       "mean_net_log_growth": float(logs[key].mean()),
                       "mean_max_drawdown": float(drawdown.mean()), "worst_max_drawdown": float(drawdown.max()),
                       "mean_fees_usd": float(np.mean([float(case["fees_usd"]) for case in cases])),
                       "fills": sum(case["fills"] for case in cases),
                       "refusals": dict(refusals)}

    rng = np.random.default_rng(plan["paired_interval_seed"])
    sample = rng.integers(count, size=(plan["paired_interval_draws"], count))
    contrasts = [(f"cap_20/{name}", f"source_80/{name}") for name in plan["methods"]]
    contrasts.extend((f"{tag}/kelly", f"{tag}/markowitz") for tag in plan["equity_caps"])
    paired = {}
    for left, right in contrasts:
        values = logs[left] - logs[right]
        paired[f"{left} - {right}"] = {
            "mean_annual_net_log_growth_difference": float(values.mean()),
            "paired_percentile_interval_95": np.quantile(values[sample].mean(axis=1), [.025, .975]).tolist(),
            "mean_terminal_loss_difference_usd": float((losses[left] - losses[right]).mean()),
            "es_difference_usd": bounds[left]["es_usd"] - bounds[right]["es_usd"],
        }
    return {"status": "complete", "paths": count, "joint_confidence": plan["joint_confidence"],
            "per_configuration_confidence": confidence, "upper_var_rank": upper_rank,
            "joint_limit_confirmed": all(row["confirmed"] for row in bounds.values()),
            "bounds": bounds, "paired": paired,
            "solver_retries_by_cap": {tag: sum(len(row["cases"][tag]["solver_retries"]) for row in records)
                                      for tag in plan["equity_caps"]},
            "reserved_outcomes_read": False}


def infrastructure_failure(index, lock, error):
    return {"index": index, "starts": lock["draws"][index], "status": "failed",
            "error": f"Worker failure: {type(error).__name__}: {error}", "cases": {}}


def run(lock, directory, output, workers):
    directory.mkdir(parents=True, exist_ok=True)
    plan = load_json(PROTOCOL)
    key = sha256(json.dumps(lock, sort_keys=True).encode()).hexdigest()
    paths = [directory / f"{key}-{i:04}.json" for i in range(plan["draws"])]
    pending = [i for i, path in enumerate(paths) if not path.is_file()]
    if pending:
        with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn"),
                                 initializer=initialize, initargs=(lock,)) as pool:
            jobs = {}
            for index in pending:
                try:
                    jobs[pool.submit(play, index)] = index
                except Exception as error:
                    write_json(paths[index], infrastructure_failure(index, lock, error))
            for completed in as_completed(jobs):
                index = jobs[completed]
                try:
                    record = completed.result()
                except Exception as error:
                    record = infrastructure_failure(index, lock, error)
                assert record["index"] == index and record["starts"] == lock["draws"][index]
                write_json(paths[index], record)
                print(index + 1, record["status"], record.get("error", ""), flush=True)
    records = [load_json(path) for path in paths]
    assert [row["starts"] for row in records] == lock["draws"]
    receipt = summarize(plan, records)
    path_receipts = [{"index": i, "sha256": sha256(path.read_bytes()).hexdigest()} for i, path in enumerate(paths)]
    write_json(output, {**receipt, "lock_id": key, "path_receipts": path_receipts})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lock", type=Path)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--checkpoints", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    with threadpool_limits(1):
        current = setup()[-1]
        if args.freeze:
            if args.lock.exists():
                raise FileExistsError(args.lock)
            write_json(args.lock, current)
            return
        if args.checkpoints is None or args.output is None:
            parser.error("both --checkpoints and --output are required to run")
        if load_json(args.lock) != current:
            raise ValueError("Frozen scenario or source version differs")
        run(current, args.checkpoints.resolve(), args.output, args.workers)


if __name__ == "__main__":
    main()
