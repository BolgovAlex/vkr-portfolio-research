"""Воспроизвести условные доли и попарный вклад выбора R90"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from attribution import analyze
from inputs import REVISION, InputError, load
from report import section, summary
from tables import aggregate, all_tables, deletions


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def run(root: Path, output: Path) -> int:
    try:
        periods, hashes = load(root)
        studies = analyze(periods)
        removed = deletions(studies)
    except (InputError, ArithmeticError) as error:
        source = error.source if isinstance(error, InputError) else "PAIR_IDENTITY"
        reason = error.reason if isinstance(error, InputError) else str(error)
        output.mkdir()
        write_json(output / "summary.json", dict(status="STOP", input_revision=REVISION, source=source, reason=reason))
        print(f"STOP {source} - {reason}", file=sys.stderr)
        return 1
    accounts, pairs = aggregate(studies, removed)
    totals = summary(studies, removed, accounts, pairs, hashes)
    text = section(studies, removed, totals)

    output.mkdir()
    for name, columns, rows in all_tables(studies, removed, accounts, pairs):
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as destination:
            writer = csv.writer(destination, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    write_json(output / "summary.json", totals)
    (output / "section.md").write_text(text, encoding="utf-8")
    print(f'{totals["periods"]} интервала, {totals["book_states"]} книг на датах, {totals["pair_states"]} сравнений')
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
