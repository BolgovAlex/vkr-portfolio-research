"""Repeat four released 2020 annual S06 scenario designs, without changing the protocol."""

from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json

DAYS = tuple(map(date.fromisoformat, ("2019-12-31", "2020-01-31", "2020-02-28", "2020-03-31")))
OUT = Path(__file__).with_name("result.json")


def saved_hashes(tree, result):
    if isinstance(tree, dict):
        for key, value in tree.items():
            if (
                key in {str(day) for day in DAYS}
                and isinstance(value, dict)
                and "selection_draws_sha256" in value
            ):
                result.setdefault(key, set()).add(value["selection_draws_sha256"])
            saved_hashes(value, result)
    elif isinstance(tree, list):
        for value in tree:
            saved_hashes(value, result)


def verify_rolling_features(history, factors, checkpoints):
    past = np.broadcast_to(history / history[-1], (len(factors), *history.shape))
    full = np.concatenate((past, factors), axis=1)
    maximum_error = 0.0
    for checkpoint in range(13):
        end = len(history) + 21 * checkpoint
        window = full[:, end - 253 : end]
        last = window[:, -1]
        daily_returns = window[:, 1:] / window[:, :-1] - 1
        expected = [
            *(last / window[:, -1 - lag] - 1 for lag in (21, 63, 126, 252)),
            *(np.std(daily_returns[:, -lag:], axis=1, ddof=1) * np.sqrt(252) for lag in (21, 63)),
            last / window[:, -252:].max(axis=1) - 1,
        ]
        actual = checkpoints[:, checkpoint]
        expected = np.stack(expected, axis=-1)
        np.testing.assert_allclose(actual, expected, rtol=1e-11, atol=2e-12)
        maximum_error = max(maximum_error, float(np.abs(actual - expected).max()))
    return maximum_error


def run():
    plan = load_json(gate.replay.PROTOCOL)
    settings, rule, config = [
        load_json(ROOT / plan[key]) for key in ("s04_protocol", "s06_protocol", "path_protocol")
    ]
    protocol = load_json(gate.PROTOCOL)
    end = date.fromisoformat(protocol["last_session"])
    assert (
        rule["historical_sessions"],
        rule["horizon_sessions"],
        config["block_sessions"],
        config["sessions_per_year"],
    ) == (253, 21, 21, 252)
    tape, windows = gate.shared_inputs(settings, rule, end)
    assert tuple(windows) == DAYS
    references = {}
    saved_hashes(load_json(gate.OUT), references)
    assert set(references) == {str(day) for day in DAYS[:-1]}
    calendar = pd.read_csv(gate.replay.s06_scenarios.CALENDAR, parse_dates=["date"]).set_index("date")
    original_solve = gate.replay.allocation.solve_allocation
    read = pd.read_parquet
    rows = []
    with threadpool_limits(limits=1):
        for ordinal, day in enumerate(DAYS):
            signal = tape[2][day]
            cut = pd.to_datetime(signal.signal_at_utc, utc=True).unique()
            assert len(cut) == 1
            cut = pd.Timestamp(cut[0])
            sessions = calendar.loc[: pd.Timestamp(day)].tail(253)
            assert len(sessions) == 253 and sessions.index[-1].date() == day and sessions.index.is_unique
            assert pd.to_datetime(sessions.daily_bar_available_at_utc, utc=True, format="mixed").le(cut).all()
            names, history = windows[day]
            assert history.shape == (253, len(names)) and np.isfinite(history).all() and (history > 0).all()
            observed = []

            def wrapped(method, terminal, probabilities, **kwargs):
                observed.append((method, terminal, probabilities))
                return original_solve(method, terminal, probabilities, **kwargs)

            selection_seed = protocol["selection_seed"] + ordinal
            evaluation_seed = protocol["evaluation_seed"] + 100 * ordinal
            with patch.object(gate.replay.allocation, "solve_allocation", wrapped):
                _, _, law, covariance, targets, factors, draw_hash = gate.design_for(
                    windows[day], rule, config, selection_seed
                )
            assert law.shape == (232, len(names)) and factors.shape == (
                config["selection_paths"],
                252,
                len(names),
            )
            assert [x[0] for x in observed] == list(gate.METHODS)
            assert all(x[1] is observed[0][1] and x[2] is observed[0][2] for x in observed)
            assert observed[0][1].shape == (config["selection_paths"], len(names))
            assert np.array_equal(observed[0][1], factors[:, -1])
            expected = references.get(str(day), set())
            assert not expected or expected == {draw_hash}, (day, expected, draw_hash)
            del factors, observed
            # Independent evaluation uses its own fixed seed; actual risk kernel uses chunks with seed + chunk index
            sel_factors, sel_index = gate.replay.s06_paths.path_factors(
                history, law, 21, 12, 16, selection_seed
            )
            _, eval_index = gate.replay.s06_paths.path_factors(history, law, 21, 12, 16, evaluation_seed)
            assert selection_seed != evaluation_seed and not np.array_equal(sel_index, eval_index)
            states = {
                method: {"weights": dict(zip(names, targets[method]))} for method in ("kelly", "markowitz")
            }
            risks = gate.independent_assess(
                names, history, law, covariance, states, config["profiles"]["moderate"], config, evaluation_seed
            )
            # Perturb actual later released input rows, then rerun the normal loader
            counts = {}

            def changed(path, *args, **kwargs):
                frame = read(path, *args, **kwargs)
                if path == gate.released.BARS:
                    selected = frame.session_date.gt(pd.Timestamp(day))
                    frame.loc[selected, "adjusted_close_archive"] *= 7
                elif path in (gate.released.ADMISSIONS, gate.released.WINDOWS):
                    selected = frame.signal_date.gt(pd.Timestamp(day))
                    if path == gate.released.ADMISSIONS:
                        frame.loc[selected, "membership_available_at_utc"] -= pd.Timedelta(days=366)
                    else:
                        frame.loc[selected, "first_session"] -= pd.Timedelta(days=366)
                else:
                    return frame
                counts[Path(path).name] = int(selected.sum())
                return frame

            with patch.object(pd, "read_parquet", changed):
                _, altered_windows = gate.shared_inputs(settings, rule, end)
            assert set(counts) == {
                gate.released.BARS.name,
                gate.released.ADMISSIONS.name,
                gate.released.WINDOWS.name,
            }
            assert counts[gate.released.BARS.name] > 0
            if day != DAYS[-1]:
                assert counts[gate.released.ADMISSIONS.name] > 0 and counts[gate.released.WINDOWS.name] > 0
            new_names, new_history = altered_windows[day]
            assert names == new_names
            np.testing.assert_array_equal(history, new_history)
            new_law = gate.replay.blocks(new_history, rule, recent=False)
            np.testing.assert_array_equal(law, new_law)
            features = gate.replay.s06_paths.market_features(history)
            assert features.shape == (len(names), 7) and np.isfinite(features).all()
            np.testing.assert_array_equal(features, gate.replay.s06_paths.market_features(new_history))
            checkpoints = gate.replay.s06_paths.update_features(history, sel_factors, 21, 12)
            assert checkpoints.shape == (16, 13, len(names), 7)
            base = np.broadcast_to(features, checkpoints[:, 0].shape)
            np.testing.assert_allclose(checkpoints[:, 0], base, rtol=1e-11, atol=2e-12)
            max_feature_error = verify_rolling_features(history, sel_factors, checkpoints)
            del altered_windows
            rows.append(
                {
                    "signal": str(day),
                    "signal_at_utc": cut.isoformat(),
                    "first_session": str(sessions.index[0].date()),
                    "last_session": str(day),
                    "history_closes": len(sessions),
                    "eligible_securities": len(names),
                    "historical_joint_blocks": len(law),
                    "annual_blocks": 12,
                    "block_sessions": 21,
                    "selection_paths": config["selection_paths"],
                    "selection_seed": selection_seed,
                    "evaluation_paths": config["evaluation_paths"],
                    "evaluation_seed": evaluation_seed,
                    "selection_draws_sha256": draw_hash,
                    "published_draw_hashes": sorted(expected),
                    "published_hash_match": draw_hash in expected if expected else None,
                    "shared_identical_terminal_matrix_for_all_methods": True,
                    "future_rows_perturbed": counts,
                    "history_law_and_market_features_unchanged": True,
                    "paths_with_rolling_feature_checks": len(checkpoints),
                    "feature_checkpoints_per_path": checkpoints.shape[1],
                    "max_rolling_feature_absolute_error": max_feature_error,
                    "moderate_risk_for_unexecuted_target_weights": risks,
                }
            )
            print(day, len(names), draw_hash, counts, flush=True)
    paths = [
        gate.released.BARS,
        gate.released.WINDOWS,
        gate.released.ADMISSIONS,
        gate.released.MANIFEST,
        gate.replay.s06_scenarios.CALENDAR,
        gate.OUT,
        gate.PROTOCOL,
        gate.replay.PROTOCOL,
        *(ROOT / plan[key] for key in ("s04_protocol", "s06_protocol", "path_protocol")),
        Path(gate.__file__),
        Path(gate.replay.__file__),
        Path(gate.replay.s06_paths.__file__),
        Path(__file__),
    ]
    return {
        "scope": "Released development inputs, fixed roster and adjusted close ratios. Risk applies to optimizer target weights before fees, fills, lot rounding and rights. The canonical S06 example and adaptive annual risk are outside the calculation.",
        "inputs_and_code": [file_info(path) for path in paths],
        "results": rows,
    }


if __name__ == "__main__":
    result = run()
    OUT.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print("PASS", OUT, flush=True)
