"""Воспроизведение статической приемки датированных срезов R80."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import Tape
from audit import analyze
from report import section
from source import SOURCE, TapeIssue, load


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    hashes = {}
    try:
        raw = load(root, hashes)
        summary, tables = analyze(raw, Tape(raw))
    except TapeIssue as exc:
        summary = {"status": exc.fields["status"], "source_commit": SOURCE, "issue": exc.fields}
        tables = {"issues.csv": [exc.fields]}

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
