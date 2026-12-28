"""Compare the frozen S05 expanded run with a second development calculation."""

import argparse
import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json


RUNS = ROOT / "runs/s05_expanded"
ARTIFACTS = (
    "predictions.parquet",
    "downside_oof.parquet",
    "monthly.csv",
    "summary.csv",
    "contrasts.csv",
    "calibration.csv",
)
ABSOLUTE_TOLERANCE = 2e-15


def table(path):
    if path.suffix == ".parquet":
        return pd.read_parquet(path)
    return pd.read_csv(path, float_precision="round_trip")


def compare_tables(reference, candidate):
    left, right = table(reference), table(candidate)
    assert left.shape == right.shape and left.columns.equals(right.columns)
    errors = {}
    for name in left.columns:
        a, b = left[name], right[name]
        if a.equals(b):
            continue
        assert a.dtype.kind == b.dtype.kind == "f", name
        assert a.isna().equals(b.isna()), name
        np.testing.assert_allclose(a, b, rtol=0, atol=ABSOLUTE_TOLERANCE, equal_nan=True, err_msg=name)
        errors[name] = float((a - b).abs().max())
    return {
        "rows": len(left),
        "columns": len(left.columns),
        "changed_columns_max_abs_error": errors,
        "max_absolute_error": max(errors.values(), default=0.0),
        "input_files": [file_info(path) for path in (reference, candidate)],
    }


def compare(reference, candidate):
    left_run = load_json(reference / "run.json")
    right_run = load_json(candidate / "run.json")
    for key in ("code_version_or_hash", "configuration", "fit_label_cutoff", "input_hashes", "versions"):
        assert left_run[key] == right_run[key], key
    assert left_run["fit_label_cutoff"] == "2021-12-31"
    assert left_run["status"] == right_run["status"] == "complete"
    assert left_run["metrics"] == right_run["metrics"]
    for folder, run in ((reference, left_run), (candidate, right_run)):
        for name, digest in run["outputs"].items():
            assert file_info(folder / name)["sha256"] == digest, name
    schedules = []
    for folder in (reference, candidate):
        fits = pd.read_json(folder / "attempts.jsonl", lines=True).query("status == 'complete'")
        fit_dates = pd.to_datetime(fits.year.astype(str) + "-01-01", utc=True)
        assert len(fits) == 129 and pd.to_datetime(fits.last_label_available, utc=True).lt(fit_dates).all()
        schedules.append(fits[["year", "model", "training_rows", "last_label_available"]])
    pd.testing.assert_frame_equal(*schedules)
    left_decision, right_decision = (load_json(path / "decision.json") for path in (reference, candidate))
    assert left_decision == right_decision
    summary = {name: compare_tables(reference / name, candidate / name) for name in ARTIFACTS}
    return {
        "comparison_platform": platform.platform(),
        "frozen_runtime_versions": left_run["versions"],
        "evaluation_cutoff": left_run["fit_label_cutoff"],
        "reference": file_info(reference / "run.json"),
        "repeat": file_info(candidate / "run.json"),
        "tables": summary,
        "same_transfer_decision": left_decision,
        "fit_attempts": len(schedules[0]),
        "absolute_tolerance_for_separate_diagnostic": ABSOLUTE_TOLERANCE,
        "identical_output_hashes": left_run["outputs"] == right_run["outputs"],
        "scope": "Numerical diagnostic on the same development inputs, separate from the existing bytewise verification.",
    }


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("repeat_id")
    args = command.parse_args()
    if not args.repeat_id.isalnum() or args.repeat_id == "run01":
        command.error("Provide the alphanumeric ID of a separate S05 run")
    result = compare(RUNS / "run01", RUNS / args.repeat_id)
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
