"""Воспроизведение статической сетки и вымышленных переходов R81."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import Blocked, CENT
from report import section
from samples import demonstrate, examples, negative_probes
from static import SOURCE, YEARS, analyze, load


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    hashes = {}
    extra, tables = {}, {}
    try:
        calendars, schedule, market, events, artificial = load(root, hashes)
        coverage, daily, gaps = analyze(calendars, schedule, market, events)
        sample_rows = examples(calendars, artificial)
        demo = demonstrate(sample_rows, calendars)
        req = sample_rows[3]["request"]
        negative = negative_probes(req)
        movement = sum(
            quantity * (req["close"]["prices_cents"][security] - req["account"]["marks_cents"][security]) * CENT
            for security, quantity in req["account"]["stock"].items()
        )
        summary = {
            "status": "OK", "source_commit": SOURCE, "scope": "US_DEVELOPMENT_STATIC_AND_SYNTHETIC",
            "real_account_transitions": 0, "market_execution_availability": "UNKNOWN",
            "static": coverage, "synthetic_cases": demo["official_cases"], "release_trace": demo["release_trace"],
            "case_2_mark_change_micro": movement,
            "example_responses": len(sample_rows), "negative_probes": len(negative),
            "rejected_required_sale": demo["rejected_required_sale"]["failed_exits"],
        }
        tables = {f"static_{year}.csv": [row for row in daily if row["year"] == year] for year in YEARS}
        tables["dependencies.csv"] = gaps
        tables["negative_checks.csv"] = negative
        extra = {
            "examples.json": sample_rows,
            "synthetic_boundaries.json": {
                key: value for key, value in demo.items() if key in ("rejected_required_sale", "year_end_pending")
            },
        }
    except Blocked as error:
        issue = {"status": error.status, "key": error.key, "scope": "sol_2", "reason": error.reason}
        summary = {"status": error.status, "source_commit": SOURCE, "issue": issue}
        tables = {"issues.csv": [issue]}

    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            write_csv(out / name, rows)
    for name, value in extra.items():
        write_json(out / name, value)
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
