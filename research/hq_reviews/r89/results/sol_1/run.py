"""Повтор Sol 1 на двух закрепленных проекциях R89"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import FORECASTS, OUTCOMES, REVISION, InputError, load_forecasts, load_manifest, load_outcomes
from missing import directional_bounds
from order import build_graphs
from report import section, summary
from study import deletions, return_days, score_day
from tables import all_tables


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def run(root: Path, output: Path) -> int:
    try:
        manifest = load_manifest(root)
        forecasts, forecast_hash = load_forecasts(root, manifest)
        try:
            graphs = build_graphs(forecasts)
        except ValueError as error:
            raise InputError(str(FORECASTS), str(error)) from error
        days, outcome_hash = load_outcomes(root, manifest, forecasts)
    except InputError as error:
        output.mkdir()
        write_json(output / "summary.json", dict(status="STOP", input_revision=REVISION, source=error.source,
                                                reason=error.reason))
        print(f"STOP {error}", file=sys.stderr)
        return 1
    scores = [score_day(day) for day in days]
    returns = return_days(days)
    bounds = directional_bounds(days)
    deleted = deletions(days, scores)
    totals = summary(days, scores, returns, graphs, bounds, deleted,
                     {str(FORECASTS): forecast_hash, str(OUTCOMES): outcome_hash})
    text = section(totals, scores)
    output.mkdir()
    for name, columns, rows in all_tables(days, scores, returns, graphs, bounds, deleted):
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as destination:
            writer = csv.writer(destination, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    write_json(output / "summary.json", totals)
    (output / "section.md").write_text(text, encoding="utf-8")
    print(f'{totals["forecasts"]} пар, {totals["forecast_dates"]} прогнозов, {totals["observed_dates"]} завершенных интервалов')
    return 0


def main() -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not args.output.is_absolute() or args.output.exists():
        parser.error("выходной каталог должен быть задан абсолютным путем и отсутствовать до запуска")
    return run(args.root.resolve(), args.output)


if __name__ == "__main__":
    raise SystemExit(main())
