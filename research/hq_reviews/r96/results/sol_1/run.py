"""Воспроизведение расчетов, главы и текста защиты R96 Sol 1"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from deliverables import csv_row, study, summary, tables
from sources import Store
from text import defense, manuscript


def run(root: Path, output: Path) -> int:
    result = study(Store(root))
    report = summary(result)
    output.mkdir()
    for name, columns, rows in tables(result):
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(csv_row(row) for row in rows)
    (output / "summary.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    (output / "manuscript.md").write_text(manuscript(result), encoding="utf-8")
    (output / "defense.md").write_text(defense(result), encoding="utf-8")
    print(f'{result.status}, {len(report["findings"]["synthetic"])} учебных года, '
          f'{len(report["findings"]["archive"])} года архива, {report["findings"]["synthetic_quantity_day_count"]} закрытия с разным количеством')
    return int(result.status == "STOP")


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
