"""Воспроизведение диагностики R99 по описи Сол 3"""

import csv
import hashlib
import io
import json
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from r99_compare import comparison, delay_intervals, stress_summary, worst_release
from r99_release import F, InputIssue, MODELS, YEARS, release_rows, require, select_pairs, validate_year
from r99_text import chapter


BASE = "92cff144d859dc3259d86781be9c00801bf24332"
R99 = Path("research/hq_reviews/r99")
MANIFEST = R99 / "sol_3.sha256"
FIELDS = {
    "years": ("transitions", "nav_micro", "submitted", "recorded"),
    "orders": ("month", "submitted", "limit_cents", "filled", "price_cents"),
    "packets": ("month", "submitted", "recorded", "cash_micro", "day_cash_micro", "reserve_micro",
                "buy_micro", "sell_micro", "fees_micro"),
    "frontier": ("u", "x_lo", "x_hi", "y_min"),
    "points": ("x", "y"),
}
KEYS = {
    "years": ("model",), "orders": ("model", "signal", "security_id"), "packets": ("model", "month"),
    "frontier": ("x_lo",), "points": ("case",),
}
RELEASE_HEADERS = ("year", "x", "y", "model", "month", "status", "slack_micro", "proceeds_micro", "fraction")


def read_tables(root):
    hashes = {}
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        dig, raw = line.split()
        name = Path(raw)
        require(name not in hashes and len(dig) == 64, MANIFEST, "INVALID_MANIFEST")
        hashes[name] = dig
    tables = {}
    versions = {}
    for name, fields in FIELDS.items():
        path = R99 / f"shared/{name}.csv"
        data = (root / path).read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        require(digest == hashes.get(path), path, "SHA256_MISMATCH")
        versions[path.as_posix()] = digest
        reader = csv.DictReader(io.StringIO(data.decode("utf-8")), strict=True)
        seen = set()
        groups = {y: [] for y in YEARS}
        for raw in reader:
            require(None not in raw and None not in raw.values(), path, "MALFORMED_CSV")
            row = {**raw, **{k: int(raw[k]) if raw[k] != "" else None for k in fields}}
            key = row["year"], *(row[k] for k in KEYS[name])
            require(key[0] in groups and key not in seen, path, f"UNEXPECTED_OR_DUPLICATE_KEY {key}")
            if "model" in row:
                require(row["model"] in MODELS, path, "UNKNOWN_MODEL")
            if "month" in row:
                require(row["month"] in range(1, 13), path, "INVALID_PACKET_MONTH")
            seen.add(key)
            groups[key[0]].append(row)
        tables[name] = groups
    return tables, versions


def _year_inputs(data, year):
    orders = {}
    for r in data["orders"][year]:
        orders.setdefault((r["model"], r["month"]), []).append(r)
    packets = {m: {r["month"]: r for r in data["packets"][year] if r["model"] == m} for m in MODELS}
    totals = {r["model"]: r for r in data["years"][year]}
    require(set(totals) == set(MODELS), year, "ANNUAL_BOOK_UNKNOWN", "UNKNOWN")
    points = {r["case"]: r for r in data["points"][year]}
    return packets, orders, totals, points


def _write(out, name, rows, header=None):
    if not rows and header is None:
        return
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as file:
        w = csv.DictWriter(file, fieldnames=list(rows[0]) if rows else header, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def _json_value(value):
    if isinstance(value, F):
        return str(value)
    raise TypeError(type(value).__name__)


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    release, stress, intervals, comparisons, details, issues = [], [], [], [], [], []
    versions = {}
    try:
        data, versions = read_tables(root)
    except FileNotFoundError as e:
        issues.append({"status": "UNKNOWN", "key": Path(e.filename).name, "reason": "PINNED_INPUT_MISSING"})
    except InputIssue as e:
        issues.append(e.record)
    except (ValueError, KeyError, UnicodeError, csv.Error) as e:
        issues.append({"status": "STOP", "key": "AUTHORIZED_INPUTS", "reason": type(e).__name__})
    else:
        for year in YEARS:
            try:
                packets, orders, totals, points = _year_inputs(data, year)
                recorded, missing = validate_year(year, packets, orders, totals)
                pairs, named, point_issues = select_pairs(year, data["frontier"][year], points)
                issues.extend(point_issues)
            except InputIssue as e:
                issues.append(e.record)
                continue
            year_rows, linked, cache = [], {}, {}
            for xy, names in sorted(pairs.items()):
                try:
                    batch = [r for model in MODELS
                             for r in release_rows(year, xy, names, model, packets[model], orders, cache)]
                except InputIssue as e:
                    issues.append({**e.record, "year": year, "x": xy[0], "y": xy[1]})
                    continue
                year_rows.extend(batch)
                for case in ("EQUAL", "FULL"):
                    if xy == named.get(case):
                        linked[case] = {(r["year"], r["model"], r["month"]): r for r in batch}
            release.extend(year_rows)
            unknown = sum(r["status"] == "UNKNOWN" or r["slack_micro"] is None for r in year_rows)
            if unknown:
                issues.append({"status": "UNKNOWN", "key": year, "reason": "DEPENDENT_RELEASE_FIELDS_UNKNOWN",
                               "rows": unknown})
            exact = []
            if all(linked.get(name) for name in ("EQUAL", "FULL")):
                try:
                    exact = comparison(linked["EQUAL"], linked["FULL"])
                except InputIssue as e:
                    issues.append(e.record)
            elif named:
                issues.append({"status": "UNKNOWN", "key": year, "reason": "MISSING_EQUAL_FULL_COMPARISON"})
            comparisons.extend(exact)
            stress.extend(stress_summary(exact, year))
            extension = delay_intervals(exact, year) if exact else []
            intervals.extend(extension)
            best = max(extension, key=lambda r: r["rescued_signals"], default=None)
            details.append({
                "year": year, "pareto_pairs": sum("PARETO" in tags for tags in pairs.values()),
                "selected_pairs": len(pairs), "computed_pairs": len(year_rows) // 36,
                "recorded_orders": recorded, "unknown_orders": missing, "release_rows": len(year_rows),
                "release_ok": sum(r["status"] == "OK" for r in year_rows),
                "release_no_base": sum(r["status"] == "NO_BASE" for r in year_rows),
                "release_unknown": unknown, "incomplete_bases": sum(r["coverage_incomplete"] for r in year_rows),
                "worst_all": worst_release(year_rows),
                "worst_equal": worst_release(list(linked.get("EQUAL", {}).values())),
                "worst_full": worst_release(list(linked.get("FULL", {}).values())),
                "extension_max": best,
            })

    _write(out, "release", release, RELEASE_HEADERS)
    _write(out, "comparison", comparisons)
    _write(out, "stress_summary", stress)
    _write(out, "delay_intervals", intervals)
    status = "STOP" if any(r["status"] == "STOP" for r in issues) else "UNKNOWN" if issues else "OK"
    findings = {
        "role": "sol_3", "status": status, "base_commit": BASE, "input_sha256": versions,
        "years": details, "stress": stress, "issues": issues,
        "scope_status": {"unrecorded_execution": "UNKNOWN", "actual_depth": "UNKNOWN",
                         "actual_spendable_cash": "UNKNOWN", "adaptive_run": "STOP"},
    }
    (out / "summary.json").write_text(json.dumps(findings, default=_json_value, ensure_ascii=False, indent=2) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(chapter(details, stress, comparisons, issues), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
