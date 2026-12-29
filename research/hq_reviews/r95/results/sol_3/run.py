"""Проверка описи и воспроизведение денежной диагностики R95"""

import csv
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from chapter import section
from measure import (
    THRESHOLD, block_spreads, blocks, direction, equal_year_means, log_bp,
    month_comparison, same_start_bounds, status,
)
from months import F, MODES, PAIRS, YEARS, InputError, build, require


BASE = "a3ec951c215cd1f6594c767f945606b6074690cc"
R95 = Path("research/hq_reviews/r95")
MONTHS = R95 / "shared/months.csv"
MANIFEST = R95 / "sol_3.sha256"
PATHS = frozenset((Path("AGENTS.md"), MONTHS, *(R95 / name for name in (
    "ADMISSION.md", "CONTRACT.md", "HQ_REVIEW_R95.md", "PLAN.md", "README.md", "sol_3-paths.txt",
))))
PANEL_COLUMNS = ("year", "pair", "status", "reason", "mean_bp", "no_rights_bp", "no_sales_bp", "neither_bp")
FLIP_COLUMNS = (
    "year", "pair", "month", "start", "end", "transitions", "mode", "full_sign", "alternative_sign",
    "full_q", "full_bp", "alternative_q", "alternative_bp", "shift_q", "shift_bp",
)


def _input_bytes(root, relative):
    try:
        return (root / relative).read_bytes()
    except FileNotFoundError as error:
        raise InputError(relative, "MISSING_INPUT", "UNKNOWN") from error


def verify(root):
    entries = {}
    manifest = _input_bytes(root, MANIFEST)
    lines = manifest.decode("utf-8").splitlines()
    for line in lines:
        fields = line.split()
        require(len(fields) == 2, MANIFEST, "INVALID_MANIFEST_LINE")
        digest, raw_name = fields
        name = Path(raw_name)
        require(name in PATHS and name not in entries, MANIFEST, "UNEXPECTED_OR_DUPLICATE_INPUT")
        require(len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest), name, "INVALID_SHA256")
        entries[name] = digest
    require(entries.keys() == PATHS, MANIFEST, "INCOMPLETE_MANIFEST")
    for name in sorted(entries):
        require(hashlib.sha256(_input_bytes(root, name)).hexdigest() == entries[name],
                name, "SHA256_MISMATCH")
    return {"base_commit": BASE, "manifest_sha256": hashlib.sha256(manifest).hexdigest(),
            "inputs": {name.as_posix(): entries[name] for name in sorted(entries)}}


def read_months(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        require(len(headers) == len(set(headers)), MONTHS, "DUPLICATE_CSV_COLUMN")
        require({"year", "month", "model"} <= set(headers), MONTHS, "MISSING_CSV_KEYS")
        rows = list(reader)
        require(all(None not in row for row in rows), MONTHS, "CSV_ROW_WITH_EXTRA_FIELDS")
        return rows


def book_boundaries(bounds):
    rows = []
    for (year, model, number), boundary in bounds.items():
        a = boundary.amounts
        rows.append({
            "year": year, "model": model, "boundary": number, "date": boundary.date.value,
            **status((boundary.date, boundary.composition, *boundary.values.values())),
            "nav_identity_checked": boundary.composition.value,
            **{f"{part}_usd": fact.value for part, fact in a.items()},
            **{f"{mode}_value_usd": fact.value for mode, fact in boundary.values.items()},
            **{f"{mode}_status": fact.status for mode, fact in boundary.values.items()},
            **{f"{mode}_reason": fact.reason for mode, fact in boundary.values.items()},
        })
    return rows


def _absolute_factor(q):
    return max(q, 1 / q)


def _largest(rows, field):
    known = [row for row in rows if row["mode"] != "interaction" and row[field] is not None]
    return max(known, key=lambda row: _absolute_factor(row[field]), default=None)


def _annual_context(calendar, mode):
    if calendar is None:
        return None
    full = calendar["full_annual_ratio_q"]
    alt = calendar[f"{mode}_annual_ratio_q"]
    adjustment = alt / full if full is not None and alt is not None else None
    return {
        "full_annual_total_bp": log_bp(full), "full_annual_mean_bp": calendar["mean_bp"],
        "annual_shift_q": adjustment, "annual_shift_total_bp": log_bp(adjustment),
        "annual_shift_mean_bp": log_bp(adjustment, 12),
    }


def _monthly_example(row, panel, books):
    if row is None:
        return None
    year, pair, month = row["year"], row["pair"], row["month"]
    calendar = next(p for p in panel if (p["year"], p["pair"]) == (year, pair))
    ids = set(pair.split("-"))
    return {
        **row, **_annual_context(calendar, row["mode"]),
        "book_inputs": [b for b in books if b["year"] == year and b["model"] in ids
                        and b["boundary"] in (month - 1, month)],
    }


def _annual_alternatives(panel, compare):
    changes = 0
    known = 0
    for row in panel:
        full = row["full_annual_ratio_q"]
        alternatives = tuple(row[f"{mode}_annual_ratio_q"] for mode in MODES[1:])
        if full is None or any(q is None for q in alternatives):
            continue
        known += 1
        if compare == "sign":
            changes += any(direction(q) != direction(full) for q in alternatives)
        elif compare == "threshold":
            changes += any(row[f"{mode}_threshold"] != row["full_threshold"] for mode in MODES[1:])
    return {"changed": changes, "known": known}


def collect(rows):
    bounds, transitions, anomalies = build(rows)
    books = book_boundaries(bounds)
    tables = {"book_boundaries": books}
    names = (
        "panel", "pair_months", "month_transfers", "boundary_transfers", "sign_changes", "blocks",
        "block_boundaries", "block_spreads", "paired_block_bounds", "equal_year_means",
    )
    tables.update((name, []) for name in names)
    yearly = {pair: [] for pair in PAIRS}
    for year in YEARS:
        for left, right in PAIRS:
            result = month_comparison(bounds, transitions, year, left, right)
            tables["panel"].append(result["annual"])
            tables["pair_months"].extend(result["details"])
            tables["month_transfers"].extend(result["changes"])
            tables["boundary_transfers"].extend(result["boundary_rows"])
            tables["sign_changes"].extend(result["flips"])
            sums, edges, products, shifts = blocks(result)
            tables["blocks"].extend(sums)
            tables["block_boundaries"].extend(edges)
            tables["block_spreads"].extend(block_spreads(result["key"], products))
            tables["paired_block_bounds"].extend(same_start_bounds(result["key"], shifts, result["totals"]))
            yearly[left, right].append(result["totals"])
    for pair, totals in yearly.items():
        tables["equal_year_means"].extend(equal_year_means("-".join(pair), totals))

    panel = tables["panel"]
    transfers = tables["month_transfers"]
    largest = _monthly_example(_largest(transfers, "shift_q"), panel, books)
    interior = _largest((b for b in tables["boundary_transfers"] if 0 < b["boundary"] < 12), "correction_q")
    flips = {(a["year"], a["pair"], a["month"]) for a in tables["sign_changes"]}
    witness = next((a for a in transfers if (a["year"], a["pair"], a["month"], a["mode"]) ==
                    ("2020", "H-M", 8, "no_rights") and a["shift_q"] is not None), None)
    benchmark = {(a["year"], a["pair"]): a["full_annual_ratio_q"] for a in panel}
    exceeds = {(a["year"], a["pair"], a["month"]) for a in transfers
               if a["mode"] != "interaction" and a["shift_q"] is not None
               and (q := benchmark[a["year"], a["pair"]]) is not None
               and _absolute_factor(a["shift_q"]) > _absolute_factor(q)}
    diagnostics = [row for row in panel if row["status"] != "OK"]
    overall = "STOP" if anomalies or any(row["status"] == "STOP" for row in diagnostics) else (
        "UNKNOWN" if diagnostics else "OK"
    )
    summary = {
        "status": overall, "input_month_rows": len(rows), "anomalies": anomalies,
        "pair_statuses": [{k: row[k] for k in PANEL_COLUMNS[:4]} for row in panel],
        "book_boundaries": len(books),
        "known_compositions": sum(b["nav_identity_checked"] is True for b in books),
        "positive_rights_boundaries": sum(b["dividend_receivables_usd"] is not None
                                          and b["dividend_receivables_usd"] > 0 for b in books),
        "zero_sales_boundaries": sum(b["unsettled_sales_usd"] == 0 for b in books),
        "zero_interactions": sum(b["mode"] == "interaction" and b["correction_q"] == 1
                                 for b in tables["boundary_transfers"]),
        "distinct_month_sign_changes": len(flips), "month_sign_changes_with_modes": len(tables["sign_changes"]),
        "annual_sign_changes": _annual_alternatives(panel, "sign"),
        "annual_threshold_changes": _annual_alternatives(panel, "threshold"),
        "positive_threshold_q": THRESHOLD, "negative_threshold_q": 1 / THRESHOLD,
        "monthly_threshold_bp": log_bp(THRESHOLD, 12),
        "largest_month_transfer": largest, "largest_interior_boundary": interior,
        "small_yearly_mean_example": _monthly_example(witness, panel, books),
        "month_transfers_exceeding_nominal_annual_total": len(exceeds),
        "scope": {
            "actual_payment_date": "UNKNOWN", "funds_available_at": "UNKNOWN",
            "strict_S01": "UNKNOWN", "annual_risk": "UNKNOWN", "market_replay": "STOP",
        },
        "result_files": {name + ".csv": len(records) for name, records in tables.items()},
    }
    return tables, summary


def _plain(x):
    if isinstance(x, F):
        return str(x)
    if isinstance(x, Decimal):
        return format(x, ".15f")
    if isinstance(x, bool):
        return int(x)
    return x


def write_csv(out, name, rows, columns=None):
    columns = columns or tuple(rows[0])
    with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: _plain(v) for k, v in row.items()} for row in rows)


def write_json(out, name, payload):
    (out / (name + ".json")).write_text(json.dumps(payload, default=_plain, ensure_ascii=False,
                                                  allow_nan=False, indent=2) + "\n", encoding="utf-8")


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    try:
        version = verify(root)
        tables, summary = collect(read_months(root / MONTHS))
    except (InputError, csv.Error, OSError, UnicodeError) as error:
        issue = error.issue if isinstance(error, InputError) else {
            "key": "AUTHORIZED_INPUTS", "reason": f"CANNOT_READ_{type(error).__name__.upper()}",
        }
        code = error.status if isinstance(error, InputError) else "STOP"
        write_json(out, "summary", {"base_commit": BASE, "status": code, "issue": issue})
        write_csv(out, "panel", [
            {"year": year, "pair": "-".join(pair), "status": code, "reason": f"{issue['key']} {issue['reason']}"}
            for year in YEARS for pair in PAIRS
        ], PANEL_COLUMNS)
        (out / "section.md").write_text(f"## Денежные границы месячного сравнения\n\n"
                                        f"{code} - {issue['key']} {issue['reason']}\n", encoding="utf-8")
        return 2
    for name, records in tables.items():
        write_csv(out, name, records, FLIP_COLUMNS if name == "sign_changes" else None)
    write_json(out, "input_versions", version)
    write_json(out, "summary", {"base_commit": BASE, **summary})
    (out / "section.md").write_text(section(tables, summary), encoding="utf-8")
    return 2 if summary["status"] == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
