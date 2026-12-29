"""Повтор реестра прав и измерения длины доступного источника"""

import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r101_coverage import monthly, path_flags, remediation, windows
from r101_registry import (
    EVENT_KEY, PATH_KEY, InputIssue, build_registry, candidates_at, count, index, require, stamp,
)
from r101_synthetic import examples
from r101_text import chapter


BASE = "2ec9bf49070d267c1ad6178c09c402a0d7a87e31"
R101 = Path("research/hq_reviews/r101")
MANIFEST = R101 / "sol_3.sha256"
FILES = {n: R101 / "shared" / f"{n}.csv" for n in ("timeline", "signals", "paths", "events")}
FILES["cohorts"] = R101 / "reference/cohorts.csv"
WINDOW_HEAD = (
    "years", "required", "first_month", "last_month", "market_status",
    "path_rows", "event_rows", "event_keys", "complete_paths",
)


def _read(root):
    hashes = {}
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        digest, raw = line.split()
        name = Path(raw)
        require(name not in hashes and len(digest) == 64, "manifest", name, "INVALID_MANIFEST_ENTRY")
        hashes[name] = digest
    tables, sources = {}, {}
    for alias, rel in FILES.items():
        data = (root / rel).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == hashes.get(rel), "manifest", rel, "SHA256_MISMATCH")
        sources[rel.as_posix()] = digest
        with io.StringIO(data.decode("utf-8")) as stream:
            rows = list(csv.DictReader(stream, strict=True))
        require(all(None not in row and None not in row.values() for row in rows), alias, rel, "INVALID_CSV_ROW")
        tables[alias] = rows
    return tables, sources


def _migrate(m):
    y, n = int(m[:4]), int(m[5:])
    return f"{y+int(n==12):04d}-{n%12+1:02d}"


def _timeline(rows):
    by_month = index(rows, ("month",), "timeline")
    require(len(by_month) == 600, "timeline", len(by_month), "EXPECTED_600_MONTHS")
    first = {25: "1996-12", 35: "1986-12", 40: "1981-12", 50: "1971-12"}
    month = first[50]
    ordered = []
    for (m,), row in sorted(by_month.items()):
        require(m == month and row["return_month"] == _migrate(m), "timeline", m, "CALENDAR_GAP")
        for years, start in first.items():
            require(row[f"y{years}"] == str(int(m >= start)), "timeline", m, "WINDOW_FLAG_MISMATCH")
        ordered.append(row)
        month = row["return_month"]
    require(month == "2021-12", "timeline", month, "INVALID_FINAL_RETURN_MONTH")
    return ordered


def _check_candidates(tables, normalized):
    cohorts = index(tables["cohorts"], ("signal_date",), "cohorts")
    signals = index(tables["signals"], PATH_KEY, "signals")
    counts = Counter(k[0] for k in signals)
    months = set()
    for (d,), row in cohorts.items():
        iso = stamp(d, "cohorts", d)
        m = iso[:7]
        require(m not in months, "cohorts", m, "MULTIPLE_SIGNAL_DATES_IN_MONTH")
        months.add(m)
        a = count(row["original_admitted"], "cohorts", d)
        q = count(row["quarantined_admissions"], "cohorts", d)
        require(a is not None and q is not None, "cohorts", d, "MISSING_ADMISSION_COUNT", "UNKNOWN")
        require(a - q == counts[d], "cohorts", d, "CANDIDATE_COHORT_COUNT_MISMATCH")
    require(set(counts) <= {d for d, in cohorts}, "signals", "signal_date", "NO_COHORT_FOR_CANDIDATE")
    require(normalized.keys() <= signals.keys(), "paths", "key", "PATH_WITHOUT_ADMITTED_CANDIDATE")


def _write(out, name, rows, header=None):
    if not rows and header is None:
        return
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]) if rows else header, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def counts(paths, events, links, month_rows, backlog, flags, timeline, by_issue, tables):
    cross = [r for r in events.values() if r["potential_after_event_year"] == 1]
    worst = max(by_issue, key=lambda a: (a["term_gap_keys"], a["linked_paths"]), default=None)
    scope = {a["month"] for a in timeline}
    affected = {tuple(r[k] for k in PATH_KEY) for r in links
                if events[tuple(r[k] for k in EVENT_KEY)]["term_gap"]}
    terms = [v for v in events.values() if v["term_gap"]]
    return {
        "candidate_keys_all": len(tables["signals"]), "path_keys_all": len(paths), "event_observations": len(links),
        "event_candidates": len(events), "repeat_rows": sum(v["repeat_rows"] for v in events.values()),
        "repeated_candidates": sum(v["repeat_rows"] > 0 for v in events.values()),
        "repeated_with_term_gaps": sum(v["repeat_rows"] > 0 and v["term_gap"] == 1 for v in events.values()),
        "metadata_conflicts": sum(v["conflict"] for v in events.values()),
        "term_gap_candidates": len(terms), "term_gap_by_basis": dict(sorted(Counter(v["basis_status"] for v in terms).items())),
        "paths_touched_by_term_gaps": len(affected),
        "paths_touched_also_price": sum(flags[p]["price"] for p in affected),
        "paths_without_linked_event_rows": sum(v["zero_link_rows"] for v in flags.values()),
        "dated_payment_candidates": sum(v["candidate_payable_on"] is not None for v in events.values()),
        "after_event_month_candidates": sum(v["potential_after_event_month"] == 1 for v in events.values()),
        "after_event_year_candidates": len(cross),
        "cross_year_witness": min(cross, key=lambda r: (r["date"], r["security_id"]), default=None),
        "after_path_end_candidate_keys": sum(bool(v["links_after_path_end"]) for v in events.values()),
        "after_path_end_links": sum(r["after_path_end_links"] for r in month_rows),
        "after_return_month_links": sum(r["after_return_month_links"] for r in month_rows),
        "after_return_year_links": sum(r["after_return_year_links"] for r in month_rows),
        "known_plan_path_end_unknown_links": sum(r["known_plan_path_end_unknown_links"] for r in month_rows),
        "paths_outside_decision_axis": sum(k[0][:7] not in scope for k in paths),
        "candidate_keys_outside_decision_axis": sum(r["signal_date"][:7] not in scope for r in tables["signals"]),
        "path_intersections_in_axis": dict(sorted(Counter(flags[p]["intersection"] for p in paths if
                                                          p[0][:7] in scope).items())),
        "entry_price_paths": sum(r["entry_price_paths"] for r in month_rows),
        "daily_price_paths": sum(r["daily_price_paths"] for r in month_rows),
        "entry_event_paths": sum(r["entry_event_paths"] for r in month_rows),
        "inside_event_paths": sum(r["inside_event_paths"] for r in month_rows),
        "source_complete_with_link_gap": sum(r["complete_with_link_gap"] for r in month_rows),
        "all_months": len(month_rows), "remediation_event_candidates": len(backlog),
        "remediation_issue_years": len(by_issue), "most_term_gaps_issue_year": worst,
    }


def run_analysis(tables):
    timeline = _timeline(tables["timeline"])
    returns = {r["month"]: r["return_month"] for r in timeline}
    paths, events, links, by_path = build_registry(tables["paths"], tables["events"], returns)
    _check_candidates(tables, paths)
    flags = path_flags(paths, events, by_path)
    months, intersections = monthly(timeline, tables["cohorts"], tables["signals"], paths, links, events, flags)
    scope_windows = windows(timeline, months, links)
    backlog, by_issue = remediation(events, links, flags)
    facts = counts(paths, events, links, months, backlog, flags, timeline, by_issue, tables)
    first = min(tables["cohorts"], key=lambda r: r["signal_date"])
    as_of = first["signal_at_utc"]
    original = candidates_at(first["signal_date"], as_of, tables["cohorts"], tables["signals"])
    reduced = candidates_at(first["signal_date"], as_of, [first],
                            [r for r in tables["signals"] if r["signal_date"] == first["signal_date"]])
    require(original == reduced, "signals", first["signal_date"], "CANDIDATE_ISOLATION_FAILURE")
    facts["candidate_isolation"] = {
        "signal_date": first["signal_date"], "as_of_utc": as_of,
        "keys": len(original["keys"]), "match_after_deleting_future": True,
    }
    return {
        "events": list(events.values()), "event_paths": links, "months": months, "windows": scope_windows,
        "intersections": intersections, "remediation_events": backlog, "remediation_by_issue": by_issue,
    }, facts


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    records, sources, facts, issues = {}, {}, {}, []
    try:
        tables, sources = _read(root)
        records, facts = run_analysis(tables)
    except FileNotFoundError as e:
        issues.append({"status": "UNKNOWN", "key": Path(e.filename).name, "reason": "PINNED_INPUT_MISSING"})
    except InputIssue as e:
        issues.append(e.record)
    except (ValueError, KeyError, UnicodeError, csv.Error) as e:
        issues.append({"status": "STOP", "key": "AUTHORIZED_INPUTS", "reason": type(e).__name__})

    training = examples()
    if not records:
        # Ось горизонтов известна из постановки, показатели покрытия остаются пустыми
        known_axis, month = [], "1971-12"
        for _ in range(600):
            next_month = _migrate(month)
            known_axis.append({"month": month, "return_month": next_month, "cohort_status": "UNKNOWN",
                               "candidate_keys": None, "path_rows": None, "event_rows": None,
                               "event_keys": None, "complete_paths": None, "actual_availability_status": "UNKNOWN"})
            month = next_month
        records["months"] = known_axis
        records["windows"] = [
            {"years": n, "required": n * 12, "first_month": f"{2021-n}-12", "last_month": "2021-11",
             "market_status": "UNKNOWN", **{k: None for k in WINDOW_HEAD[5:]}}
            for n in (25, 35, 40, 50)
        ]
    for name, rows in records.items():
        _write(out, name, rows)
    _write(out, "synthetic", training)
    status = "STOP" if any(r["status"] == "STOP" for r in issues) else "UNKNOWN" if issues else "OK"
    payload = {
        "role": "sol_3", "status": status, "base_commit": BASE, "input_sha256": sources,
        "findings": facts, "windows": records["windows"], "synthetic": training, "issues": issues,
        "scope_status": {"full_market_universe": "UNKNOWN", "market_completed_years": "UNKNOWN",
                         "actual_payment_and_cash": "UNKNOWN", "new_market_walk": "STOP"},
    }
    (out / "summary.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(chapter(records["windows"], facts, training, issues), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
