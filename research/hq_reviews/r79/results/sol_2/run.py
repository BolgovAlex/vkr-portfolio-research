"""Воспроизведение календаря R79 Sol 2 из входов группы ledger."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import analyze
from inputs import InputIssue, SOURCE, load
from report import section


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    hashes = {}
    try:
        summary, tables = analyze(load(root, hashes))
    except InputIssue as exc:
        summary = {"status": exc.as_row["status"], "source_commit": SOURCE, "issue": exc.as_row}
        tables = {"issues.csv": [exc.as_row]}

    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            write_csv(out / name, rows)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    (out / "input.sha256").write_text(
        "".join(f"{digest}  {path}\n" for path, digest in sorted(hashes.items())), encoding="utf-8",
    )
    manifest = [
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    ]
    (out / "output.sha256").write_text("".join(manifest), encoding="utf-8")
    return summary["status"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    if run(args.root, args.out) != "OK":
        parser.exit(1)
