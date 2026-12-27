"""Повтор разложения R78 Sol 2 из выданной сетки и архивных NAV."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import analyze
from inputs import load
from report import figure, section


INTERVAL_COLUMNS = (
    "year", "period", "start", "end", "sessions", "pair", "status", "reason",
    "endpoint_growth_ratio", "d_bp", "before_last_bp", "last_day_bp", "abs_all_days_bp",
    "last_day_abs_share_pct", "largest_day", "largest_day_bp", "largest_day_abs_share_pct",
    "top3_days", "top3_days_abs_share_pct", "sign_full", "sign_before_last", "sign_differs", "opposite_signs",
)
DAILY_COLUMNS = (
    "year", "period", "start", "end", "date", "end_execution_close", "B_M_bp", "B_H_bp", "H_M_bp", "pair_identity",
)


def write_csv(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    periods, source, hashes = load(root)
    summary, daily = analyze(periods, source)
    out.mkdir(parents=True, exist_ok=False)

    intervals = (
        row | {"top3_days": "|".join(row.get("top3_days", []))}
        for row in summary["intervals"]
    )
    write_csv(out / "intervals.csv", INTERVAL_COLUMNS, intervals)
    write_csv(out / "daily.csv", DAILY_COLUMNS, daily)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    (out / "boundaries.svg").write_text(figure(summary), encoding="utf-8")
    (out / "input.sha256").write_text(
        "".join(f"{digest}  {path}\n" for path, digest in sorted(hashes.items())), encoding="utf-8",
    )
    manifest = [
        f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in sorted(out.iterdir())
    ]
    (out / "output.sha256").write_text("".join(manifest), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.root, args.out)
