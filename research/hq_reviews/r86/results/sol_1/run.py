"""Воспроизвести сравнение трех оценок и границы счета R86"""

from argparse import ArgumentParser
import csv
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from inputs import KEY_NAMES, MANIFEST_HASH, ROUND, InputError, read_csv, read_samples, require, verified_inputs
from report import account_bound_rows, date_summary, decimal, fmt_json, gaps_summary, section
from study import METRIC_NAMES, date_bounds, estimates_rows, gap_rows, mask_errors, mask_rows, metrics


REVISION = "908e0b2ae70ff365adea33568d6360745e4c7537"
ESTIMATE_COLUMNS = (*KEY_NAMES, "method", "estimate_cents", "reason")
GAP_COLUMNS = (*KEY_NAMES, "focus", "source_status", "source_reason", "prev_cents", "mean5_cents", "med5_cents",
               "med5_reason", "reference_status")
MASK_COLUMNS = (*KEY_NAMES, "event", "true_cents", "prev_cents", "mean5_cents", "med5_cents", "med5_reason",
                "prev_signed_bp", "mean5_signed_bp", "med5_signed_bp", "prev_abs_bp", "mean5_abs_bp", "med5_abs_bp",
                "med5_minus_prev_abs_bp", "med5_minus_mean5_abs_bp",
                "med5_minus_prev_abs_account_bp", "med5_minus_mean5_abs_account_bp")
ERROR_COLUMNS = ("year", "sample", "comparison", "method", "known", "available", "common", "coverage", *METRIC_NAMES, "status")
DELTA_COLUMNS = ("year", "sample", "method", "reference", "known", "available_med5", "available_reference", "common",
                 "mean_delta_abs_bp", "mean_delta_abs_account_bp", "wins", "ties", "losses", "status")
COVERAGE_COLUMNS = (*KEY_NAMES[:3], "active", "known_truth", "prev_available", "mean5_available", "med5_available",
                    "common", "insufficient_history", "missing_history", "status", "reason")
BOUND_COLUMNS = (*KEY_NAMES[:3], "method", "upward_bp", "downward_bp", "absolute_bound_bp", "direction",
                 "upper_codes", "lower_codes")


def csv_value(value):
    return decimal(value) if isinstance(value, Fraction) else value


def write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({key: csv_value(value) for key, value in row.items()} for row in rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def check_baseline(root, errors):
    source = read_csv(root / ROUND / "baseline/errors.csv")
    compared = {(row["year"], row["sample"], row["method"]): row for row in errors if row["comparison"] == "ALL3"}
    for row in source:
        key = (row["year"], row["sample"], row["method"])
        new = compared[key]
        for field in ("known", "available", "common", "mae_bp", "p50_bp", "p95_bp", "max_bp", "above100", "mean_signed_bp"):
            require(str(csv_value(new[field])) == row[field], (*key, field), "метрика расходится со сводкой штаба")
    require(len(source) == 18, "baseline/errors.csv", "неполная контрольная сводка")
    return len(source)


def study(root, output):
    input_hashes = verified_inputs(root)
    samples = read_samples(root)
    masks = mask_errors(samples)
    errors, deltas = metrics(masks)
    baseline_checks = check_baseline(root, errors)
    coverage, bounds = date_bounds(samples)
    gaps = gap_rows(samples)
    full = date_summary(coverage, bounds)
    gap_summary = gaps_summary(gaps)
    require(len(gaps) == 408 and sum(row["focus"] for row in gaps) == 20,
            "CLOSE", "не совпало число пропусков или приоритетных ключей")
    result = dict(status="OK", input_revision=REVISION, declared_input_manifest_sha256=MANIFEST_HASH, inputs=input_hashes,
                  close_keys=len(samples), masks=len(masks), baseline_metric_checks=baseline_checks,
                  event_masks=sum(mask.row.event_rows > 0 for mask in masks),
                  gaps=gap_summary, date_bounds=full,
                  common_mask_errors=[fmt_json(row) for row in errors if row["comparison"] == "ALL3"],
                  paired_deltas=[fmt_json(row) for row in deltas],
                  prices_on_real_gaps=dict(status="UNKNOWN", reason="контрольного закрытия в опыте нет"),
                  market_use=dict(status="STOP", key="R86/MASK", reason="допуск ограничен статическим маскированием"))
    text = section(errors, deltas, gap_summary, full, bounds, masks)
    output.mkdir()
    tables = (
        ("estimates", ESTIMATE_COLUMNS, estimates_rows(samples)),
        ("gaps", GAP_COLUMNS, gaps),
        ("mask_deltas", MASK_COLUMNS, mask_rows(masks)),
        ("errors", ERROR_COLUMNS, errors),
        ("pair_deltas", DELTA_COLUMNS, deltas),
        ("account_coverage", COVERAGE_COLUMNS, coverage),
        ("account_bounds", BOUND_COLUMNS, account_bound_rows(bounds)),
    )
    for name, columns, rows in tables:
        write_csv(output / f"{name}.csv", columns, rows)
    write_json(output / "summary.json", result)
    (output / "section.md").write_text(text, encoding="utf-8")
    print(f'{len(samples)} оценок, {len(masks)} масок, {full["BOTH"]["covered_dates"]} полных дат')


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    require(not args.output.exists(), str(args.output), "выходной каталог должен отсутствовать")
    try:
        study(args.root.resolve(), args.output)
    except InputError as error:
        args.output.mkdir()
        write_json(args.output / "summary.json",
                   dict(status="STOP", input_revision=REVISION, issues=[error.issue]))
        print(f'STOP {error.issue["key"]}. {error.issue["reason"]}', file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
