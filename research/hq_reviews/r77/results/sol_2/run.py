"""Воспроизведение раздела R77 Sol 2 из девяти выданных журналов."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from analysis import analyze
from journal import load
from report import figure, section


def run(root, out):
    dates, books, weights, risk, hashes = load(root)
    summary, daily = analyze(dates, books, weights, risk)
    out.mkdir(parents=True, exist_ok=False)

    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(summary), encoding="utf-8")
    (out / "trajectories.svg").write_text(figure(dates, books, summary), encoding="utf-8")
    with (out / "full_daily_bh.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(daily[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(daily)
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
