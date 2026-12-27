"""Повтор статической сетки и полностью вымышленных последовательностей R82."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter import Blocked
from report import section
from static import SOURCE, analyze as analyze_static, load
from synthetic import analyze as analyze_fixtures


def write_csv(path, rows):
    columns = tuple(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run(root, out):
    hashes, tables, snapshots = {}, {}, []
    try:
        inputs, fixtures = load(root, hashes)
        static, static_tables = analyze_static(inputs)
        synthetic, synthetic_tables, snapshots = analyze_fixtures(fixtures, inputs.calendars)
        tables = static_tables | synthetic_tables
        summary = {
            "status": "OK", "scope": "US_STATIC_AND_SYNTHETIC_2019_2021", "source_commit": SOURCE,
            "market_account_transitions": 0, "market_annual_outcomes": "UNKNOWN",
            "static": static, "static_prefix_matches": len(static_tables["static_prefix_checks.csv"]),
            "first_active_price_gap": next(row for row in static_tables["static_dependencies.csv"]
                                           if row["field"] == "price" and row["scope"] == "active"),
            "synthetic": synthetic, "synthetic_transitions": sum(book["sessions"] for book in synthetic["books"]),
            "probe_boundaries": [
                row for row in synthetic_tables["synthetic_probes.csv"]
                if row["year"] == "2019" and row["case"] not in (
                    "unknown_event_on_zero_opening_position", "unknown_event_on_positive_opening_position",
                )
            ],
        }
    except Blocked as error:
        issue = {"status": error.status, "key": error.key, "scope": "sol_2", "reason": error.reason}
        summary = {"status": error.status, "source_commit": SOURCE, "issue": issue}
        tables = {"issues.csv": [issue]}

    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            write_csv(out / name, rows)
    if snapshots:
        write_json(out / "synthetic_probe_states.json", snapshots)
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
