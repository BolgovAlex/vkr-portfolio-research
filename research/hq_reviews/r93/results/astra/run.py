"""Публикация изолированных проб R93 Astra"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import analysis
import chapter
import decision


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(root, out):
    if root.resolve() != decision.ROOT:
        raise ValueError("repository root")
    out.mkdir(parents=True, exist_ok=False)
    data = analysis.analyze(analysis.cases())
    proofs, first, second, fees, checks = data
    report = analysis.summary(*data)
    save(out / "proofs.json", proofs)
    save(out / "checks.json", checks)
    save(out / "summary.json", report)
    table(out / "opening.csv", first)
    table(out / "second.csv", second)
    table(out / "tariffs.csv", fees)
    (out / "section.md").write_text(chapter.section(report, first, second, fees), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
