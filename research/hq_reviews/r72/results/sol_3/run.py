"""Детерминированный статический расчет R72 Сол 3 на CPython 3.13"""

from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from audit import Calendar, index, mapped_closes, prefix_report, price_index, require, verify_layout
from chapter import section
from coverage import conditional_report, gaps_report, links_and_chains
from examples import examples


BASE_SHA = "c2162facf06821a7fe9de02d1195776b2c275dd9"
HQ = Path("research/hq_reviews")
LAYOUTS = ("windows", "sessions", "universe", "closes", "coverage", "events", "conditional")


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
    projections = hq / "r71/layout"
    layouts = json.loads((projections / "sources.json").read_bytes())
    data = {}
    for name in LAYOUTS:
        path = projections / f"{name}.csv"
        require(sha(path) == layouts[name]["output"], (name, "projection hash"))
        data[name] = read_rows(path)
    calendar = Calendar(data["windows"], data["sessions"], data["universe"])

    prices = hq / "r72/prices"
    manifest = json.loads((prices / "manifest.json").read_bytes())
    for file in ("prices.csv", "prefixes.csv"):
        require(sha(prices / file) == manifest["sha256"][file], (file, "prepared prices hash"))
    require(manifest["account_runs"] == 0 and manifest["account_use"] == "NOT_GRANTED", "admission scope")
    price_rows = read_rows(prices / "prices.csv")
    statuses = Counter(f"{row['phase']}/{row['status']}" for row in price_rows)
    require(statuses == manifest["rows"] and statuses["close/UNKNOWN"] == 43, "source price statuses")
    phases = price_index(price_rows, calendar)
    events, proposals, projection, coverage = (index(data[n], n) for n in ("events", "conditional", "closes", "coverage"))
    verify_layout(phases, events, proposals, projection, coverage)
    mapping = mapped_closes(phases["close"], events, proposals, phases["conditional_close"])
    candidates = {key for key, result in mapping.items() if result["candidate"]}
    require(candidates == proposals.keys(), "projected pair coverage")

    links, chains = links_and_chains(calendar, phases, mapping, events, projection, coverage)
    links.sort(key=lambda row: (row["signal"], row["date"], row["security_id"]))
    gaps = gaps_report(calendar, chains, candidates)
    contributions = conditional_report(chains, candidates, proposals)
    prefix_source = index(read_rows(prices / "prefixes.csv"), "prefix manifest", lambda row: row["through"])
    prefixes = prefix_report(calendar, price_rows, events, proposals, prefix_source, mapping)

    sample, checks, returns = examples()
    with_events = [r for r in links if r["coverage"] == "REPORTED"]
    missing = Counter(r["close_gap"] for r in links if r["base_status"] == "UNKNOWN")
    report = dict(assignment_sha=BASE_SHA, prices_base=manifest["base"], price_protocol=manifest["protocol"],
                  price_admission=manifest["admission"], input_price_csv_sha256=manifest["sha256"]["prices.csv"],
                  source_price_status_counts=dict(statuses), windows=len(calendar.signals),
                  daily_transitions=sum(len(v) for v in calendar.days.values()), event_keys=len(with_events),
                  event_close_unknown=sum(r["base_status"] == "UNKNOWN" for r in with_events),
                  event_price_changes_observed=sum(r["strict_price_change_status"] == "OK" for r in with_events),
                  ordinary_unknown_preserved=sum(r["base_status"] == "UNKNOWN" for r in links),
                  ordinary_unknown_daily_breakdown=dict(missing),
                  linked_separate_candidates=len(candidates), boundary_prefix_checks=len(prefixes),
                  account_use="NOT_GRANTED", actual_payment="UNKNOWN", actual_spendability="UNKNOWN",
                  fully_observed_event_total_return="UNKNOWN")
    require(report["ordinary_unknown_preserved"] == statuses["close/UNKNOWN"], "lost ordinary price gap")
    tables = dict(links=links, gaps=gaps, conditional=contributions, prefix_checks=prefixes,
                  synthetic_checks=checks, synthetic_returns=returns)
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
