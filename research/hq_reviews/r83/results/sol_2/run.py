"""Сборка артефактов датированной выдачи и вымышленных примеров R83."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from experiment import analyze as analyze_experiment
from report import section
from static import Failed, SOURCE, YEARS, analyze as analyze_feed, load


def write_csv(path, rows):
    columns = tuple(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(root, out):
    hashes, tables, paths = {}, {}, {}
    try:
        calendars, schedule, projections = load(root, hashes)
        static, first_tables = analyze_feed(calendars, schedule, projections)
        synthetic, second_tables, paths = analyze_experiment(calendars)
        tables = first_tables | second_tables
        summary = {
            "status": "OK", "source_commit": SOURCE, "scope": "US_STATIC_AND_SYNTHETIC_2019_2021",
            "market_account_transitions": 0, "market_annual_outcomes": "UNKNOWN",
            "static": static, "synthetic": synthetic,
            "main_log_diff_bp": {
                year: {row["pair"]: row["log_diff_bp"] for row in tables["comparison.csv"] if row["year"] == year}
                for year in YEARS
            },
        }
    except Failed as error:
        summary = {"status": error.issue["status"], "source_commit": SOURCE, "issue": error.issue}
        tables = {"issues.csv": [error.issue]}

    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            write_csv(out / name, rows)
    if paths:
        write_json(out / "synthetic_paths.json", paths)
    write_json(out / "summary.json", summary)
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
