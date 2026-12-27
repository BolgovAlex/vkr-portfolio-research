"""Повтор статической и вымышленной проверки R74 Сол 3"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from chapter import section
from projection import require, static_pairs
from synthetic import CAPITAL_MICRO, examples, nav_errors


BASE_SHA = "8666133aded17469ccb5cfc4042db693983c1108"
HQ = Path("research/hq_reviews")
LAYOUTS = ("windows", "sessions", "events", "coverage", "closes", "conditional")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        require(sha(root / relative) == digest, relative)


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def analyze(root):
    hq = root / HQ
    stage = hq / "r74/m04"
    project = json.loads((stage / "inputs.json").read_bytes())
    calendar = stage / "calendar.csv"
    require(project["budget_granted"] == 0 and sha(calendar) == project["calendar_sha256"], "M04 calendar checksum and admission")
    for relative, expected in project["sha256"].items():
        require(sha(hq / relative) == expected, relative)

    layout = hq / "r71/layout"
    sources = json.loads((layout / "sources.json").read_bytes())
    rows = {}
    for name in LAYOUTS:
        path = layout / f"{name}.csv"
        require(sha(path) == sources[name]["output"], (name, "projection hash"))
        rows[name] = read_rows(path)
    price_manifest = json.loads((hq / "r72/prices/manifest.json").read_bytes())
    prices = hq / "r72/prices/prices.csv"
    require(sha(prices) == price_manifest["sha256"]["prices.csv"] and price_manifest["account_use"] == "NOT_GRANTED",
            "price projection checksum and admission")
    calendar_rows, report = static_pairs(rows["windows"], rows["sessions"], read_rows(calendar), rows["events"], rows["coverage"],
                                         rows["closes"], rows["conditional"], read_rows(prices))

    synthetic_rows, sample, repeated = examples()
    errors = nav_errors(synthetic_rows)
    report.update(assignment_sha=BASE_SHA, project=project["project"], slot_calendar_sha256=project["calendar_sha256"],
                  price_csv_sha256=price_manifest["sha256"]["prices.csv"], budget_granted=project["budget_granted"],
                  initial_capital_micro=CAPITAL_MICRO, raw_fingerprints_status="UNKNOWN", actual_spendability="UNKNOWN",
                  terminal_year_outcome="UNKNOWN", synthetic_cases=len(synthetic_rows),
                  synthetic_stop=sum(r["status"] == "STOP" for r in synthetic_rows),
                  synthetic_unknown=sum(r["status"] == "UNKNOWN" for r in synthetic_rows),
                  within_next_window_proposals=sum(r["timing"] == "NEXT_WINDOW" and r["regime"] == "0" for r in calendar_rows),
                  after_horizon_proposals=sum(r["timing"] == "AFTER_HORIZON" and r["regime"] == "0" for r in calendar_rows))
    tables = dict(pairs=calendar_rows, synthetic_pairs=synthetic_rows, repeated_reads=repeated, nav_errors=errors)
    return report, tables, sample


def run(root, out):
    verify_inputs(root)
    report, tables, sample = analyze(root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_rows(out / f"{name}.csv", rows)
    write_json(out / "summary.json", report)
    write_json(out / "example.json", sample)
    (out / "section.md").write_text(section(report, tables), encoding="utf-8")
    checksums = [f"{sha(path)}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
