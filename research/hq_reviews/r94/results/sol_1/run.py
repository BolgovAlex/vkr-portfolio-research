"""Воспроизведение панели и пороговых таблиц R94 Sol 1"""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from frontier import frontier
from metrics import build_books, load_inputs
from report import bridge_rows, chapter, panel_rows, summary, tables


def run(root: Path, output: Path) -> int:
    windows, days, inputs = load_inputs(root)
    books = build_books(windows, days)
    frontiers = {key: frontier(values) for key, values in books.items()}
    panel, bridge = panel_rows(books), bridge_rows(books)
    result = summary(books, frontiers, panel, bridge, inputs)
    output.mkdir()
    for name, columns, rows in tables(books, frontiers, panel, bridge):
        with (output / f"{name}.csv").open("w", encoding="utf-8", newline="") as destination:
            writer = csv.DictWriter(destination, columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (output / "summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(chapter(books, frontiers, bridge, result), encoding="utf-8")
    print(f'{result["status"]}, {result["panel_ok"]}/{result["panel_rows"]} пар, '
          f'{result["exact_windows"]} карт, {result["map_cells"]} ячейки')
    return int(result["status"] == "STOP")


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
