"""Воспроизвести R88 Sol 1 на закрепленных производных входах"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from inputs import REVISION, InputError, read_inputs
from limits import analyze
from report import section, summary
from tables import all_tables


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def run(root: Path, output: Path) -> int:
    try:
        issues, hashes = read_inputs(root)
    except InputError as error:
        output.mkdir()
        write_json(output / "summary.json", dict(status="STOP", input_revision=REVISION,
                                                source=error.source, reason=error.reason))
        print(f"STOP {error}", file=sys.stderr)
        return 1
    days = analyze(issues)
    totals = summary(issues, days, hashes)
    text = section(days, totals)

    output.mkdir()
    for name, columns, rows in all_tables(days):
        with (output / f"{name}.csv").open("w", newline="", encoding="utf-8") as destination:
            writer = csv.writer(destination, lineterminator="\n")
            writer.writerow(columns)
            writer.writerows(rows)
    write_json(output / "summary.json", totals)
    (output / "section.md").write_text(text, encoding="utf-8")
    print(f"{len(issues)} ключей, {len(days)} дат, {totals['paired_date']['grid']} составов на 09.12.2021")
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
