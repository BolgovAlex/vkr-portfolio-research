"""Prepare local WIND lookup lists and inspect exported tables without modifying them."""

import argparse
import csv
import gzip
import hashlib
import json
import os
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from zipfile import BadZipFile


REPO = Path(__file__).resolve().parents[2]
SESSION_DOCS = REPO / "research" / "wind_sessions"
ADMISSIONS = REPO / "research" / "data_foundation" / "s02" / "admissions.parquet"
OUTCOMES = ADMISSIONS.with_name("development_outcomes.parquet")
FUNDAMENTALS = REPO / "research" / "data_foundation" / "s03" / "provenance_development.parquet"
EXECUTION_CALENDAR = REPO / "research" / "stages/s04/close_acceptance" / "status" / "coverage_by_session.csv"
EXECUTION_KEYS = EXECUTION_CALENDAR.with_name("daily_volume_matches.csv.gz")
TERMINAL_KEYS = EXECUTION_CALENDAR.parents[1] / "terminal" / "s02_screen_2010_2021.csv"
CHILD_QUOTE_COVERAGE = REPO / "research" / "stages/s04/evidence_r5" / "quote_coverage.json"
ADMISSION_QUARANTINES = (
    REPO / "research" / "stages/s02/mdt_identity" / "quarantine_keys.csv",
    REPO / "research" / "stages/s02/identity_round2" / "admission_quarantine_keys.csv",
    REPO / "research" / "stages/s02/identity_round3" / "admission_quarantine_keys.csv",
)
LABEL_QUARANTINES = (
    REPO / "research" / "stages/s02/identity_round2" / "label_quarantine_keys.csv",
    REPO / "research" / "stages/s02/identity_round3" / "label_quarantine_keys.csv",
)
DRAFT_END = date(2021, 12, 31)
MISSING = {
    "", "-", "--", "n/a", "na", "null", "nan", "no data", "#n/a", "#value!", "#ref!", "#name?",
    "#num!", "#div/0!", "#null!", "#spill!", "#calc!", "#getting_data",
}


def digest(path):
    with path.open("rb") as file:
        checksum = hashlib.sha256()
        while block := file.read(1024 * 1024):
            checksum.update(block)
        return checksum.hexdigest()


def write_tsv(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file, delimiter="\t", lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def prepare_fundamentals(lookup, read_table):
    value_column = "reported_operating_cashflow_total_to_assets_end"
    columns = ["signal_date", "security_id", "ticker", "issuer_name", value_column]
    controls_by_day = {date(2000, 12, 29): 2, date(2001, 8, 31): 2, date(2008, 9, 30): 1}
    rows_by_day = {day: [] for day in controls_by_day}
    for row in read_table(FUNDAMENTALS, columns=columns).to_pylist():
        signal = date.fromisoformat(row["signal_date"])
        if signal in rows_by_day:
            rows_by_day[signal].append(row)
    sample = []
    covered_issuers = set()
    for signal, matched_count in controls_by_day.items():
        ordered = sorted(rows_by_day[signal], key=lambda row: row["security_id"])
        for missing, target in ((False, matched_count), (True, 5)):
            selected = 0
            for row in ordered:
                name = row["issuer_name"]
                issuer = name.strip().casefold() if name else row["security_id"]
                if (row[value_column] is None) != missing or issuer in covered_issuers:
                    continue
                covered_issuers.add(issuer)
                sample.append((signal, row["security_id"], row["ticker"], name,
                               "missing_in_baseline" if missing else "baseline_control"))
                selected += 1
                if selected == target:
                    break
    write_tsv(lookup / "dev_s03_filing_pilot.tsv",
              ("signal_date", "security_id", "historical_ticker", "issuer", "purpose"), sample)
    return len(sample)


def read_key_rows(paths, fields):
    combined = set()
    for path in paths:
        with path.open(encoding="utf-8-sig", newline="") as file:
            combined.update(tuple(row[field] for field in fields) for row in csv.DictReader(file))
    return combined


def prepare_unknown_outcomes(lookup, read_table):
    fields = ("signal_date", "security_id")
    admission_exclusions = read_key_rows(ADMISSION_QUARANTINES, fields)
    label_exclusions = read_key_rows(LABEL_QUARANTINES, fields)
    data_columns = (*fields, "label_end_date", "provider_ticker", "outcome_category", "status")
    sample = []
    for row in read_table(OUTCOMES, columns=list(data_columns)).to_pylist():
        signal = cell_text(row["signal_date"])[:10]
        end = cell_text(row["label_end_date"])[:10]
        key = (signal, row["security_id"])
        if key in admission_exclusions or not end or end > DRAFT_END.isoformat():
            continue
        if row["outcome_category"] == "unknown" or key in label_exclusions:
            status = "label_quarantine" if key in label_exclusions else row["status"]
            sample.append((*key, end, row["provider_ticker"], status))
    write_tsv(lookup / "dev_s02_unknown_outcomes.tsv",
              (*fields, "label_end_date", "legacy_provider_ticker", "baseline_status"), sorted(sample))
    return len(sample)


def prepare(root):
    from pyarrow.parquet import read_table

    columns = ["signal_date", "security_id", "ticker", "issuer_name"]
    admissions = read_table(ADMISSIONS, columns=columns).to_pylist()
    lookup = root / "lookup"
    lookup.mkdir(parents=True, exist_ok=True)
    for directory in ("dev_inbox", "reserved_inbox", "pilot_inbox", "audit"):
        (root / directory).mkdir(exist_ok=True)

    seeds = {"dev": {}, "reserved": {}}
    dates = {"dev": set(), "reserved": set()}
    for row in admissions:
        signal = row["signal_date"].date()
        phase = "dev" if signal <= DRAFT_END else "reserved"
        dates[phase].add(signal)
        # These are search hints from the current release, not confirmed WIND symbols
        # and not the start/end of a listing. A ticker can map to multiple issues.
        security_id = row["security_id"]
        key = (security_id, row["ticker"])
        previous = seeds[phase].get(key)
        if previous is None:
            seeds[phase][key] = [signal, signal, 1, row["issuer_name"]]
        else:
            previous[0] = min(previous[0], signal)
            previous[1] = max(previous[1], signal)
            previous[2] += 1

    for phase, phase_seeds in seeds.items():
        write_tsv(
            lookup / f"{phase}_issue_search.tsv",
            ("security_id", "cusip_if_available", "historical_ticker", "issuer",
             "first_observed_signal", "last_observed_signal", "signal_rows"),
            (
                (key, key.removeprefix("CUSIP.") if key.startswith("CUSIP.") else "",
                 ticker, name, first, last, count)
                for (key, ticker), (first, last, count, name) in sorted(phase_seeds.items())
            ),
        )
        write_tsv(lookup / f"{phase}_membership_dates.tsv", ("as_of_date",),
                  ((signal,) for signal in sorted(dates[phase])))
    with EXECUTION_CALENDAR.open(encoding="utf-8-sig", newline="") as file:
        write_tsv(
            lookup / "dev_s04_execution_dates.tsv", ("trade_date", "existing_s04_keys"),
            ((row["day"], row["s04_keys"]) for row in csv.DictReader(file)),
        )
    with gzip.open(EXECUTION_KEYS, "rt", encoding="utf-8", newline="") as file:
        write_tsv(
            lookup / "dev_s04_execution_keys.tsv", ("security_id", "trade_date", "historical_ticker"),
            ((row["security_id"], row["day"], row["source_symbol"]) for row in csv.DictReader(file)),
        )
    with TERMINAL_KEYS.open(encoding="utf-8-sig", newline="") as file:
        terminal_columns = ("security_id", "provider_ticker", "signal_date", "label_end_date", "snapshot_status")
        write_tsv(lookup / "dev_s04_terminal_cases.tsv", terminal_columns,
                  (tuple(row[field] for field in terminal_columns) for row in csv.DictReader(file)))
    coverage = json.loads(CHILD_QUOTE_COVERAGE.read_text(encoding="utf-8"))["coverage"]
    child_ids = {"CDK": "12508E101", "VSM": "92532W103"}
    write_tsv(lookup / "dev_s04_child_quote_gaps.tsv", ("historical_ticker", "cusip", "trade_date"),
              ((ticker, cusip, day) for ticker, cusip in child_ids.items() for day in coverage[ticker]["gaps"]))
    fundamental_sample_count = prepare_fundamentals(lookup, read_table)
    unknown_outcome_count = prepare_unknown_outcomes(lookup, read_table)

    for name in ("README.md", "s02_requests.tsv", "s04_requests.tsv", "s02_gap_register.md",
                 "s04_gap_register.md", "bulk_and_fundamentals.md", "export_log_template.tsv"):
        source = SESSION_DOCS / name
        if source.is_file():
            (lookup / name).write_bytes(source.read_bytes())
    return {
        "root": str(root),
        "scope": "existing-release lookup only, not an entitlement or a definition of the full universe",
        "inputs": {path.relative_to(REPO).as_posix(): digest(path) for path in (
            ADMISSIONS, OUTCOMES, FUNDAMENTALS, EXECUTION_CALENDAR, EXECUTION_KEYS,
            TERMINAL_KEYS, CHILD_QUOTE_COVERAGE, *ADMISSION_QUARANTINES, *LABEL_QUARANTINES
        )},
        "issue_ticker_pairs": {phase: len(rows) for phase, rows in seeds.items()},
        "distinct_issues_in_seed": {phase: len({key for key, _ in rows}) for phase, rows in seeds.items()},
        "membership_dates": {phase: len(rows) for phase, rows in dates.items()},
        "fundamental_pilot_keys": fundamental_sample_count,
        "unknown_development_outcome_keys": unknown_outcome_count,
    }


@contextmanager
def open_rows(path, encoding, delimiter, sheet):
    if path.suffix.lower() == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError as error:
            raise ValueError("XLSX inspection needs openpyxl. Inspect a static CSV export if unavailable.") from error
        book = load_workbook(path, read_only=True, data_only=False)
        try:
            if sheet is None and len(book.sheetnames) != 1:
                raise ValueError(f"Select --sheet from {book.sheetnames}")
            tab = book[sheet] if sheet is not None else book.active
            yield static_rows(tab)
        finally:
            book.close()
        return

    actual_encoding = encoding or "utf-8-sig"
    if encoding is None:
        with path.open("rb") as probe:
            if probe.read(2) in (b"\xff\xfe", b"\xfe\xff"):
                actual_encoding = "utf-16"
    with path.open(encoding=actual_encoding, newline="") as file:
        actual_delimiter = delimiter
        if actual_delimiter is None:
            if path.suffix.lower() == ".tsv":
                actual_delimiter = "\t"
            else:
                sample = file.read(65536)
                file.seek(0)
                try:
                    actual_delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
                except csv.Error:
                    actual_delimiter = ","
        yield csv.reader(file, delimiter=actual_delimiter, strict=True)


def static_rows(tab):
    for row in tab.iter_rows():
        if any(cell.data_type == "f" for cell in row):
            raise ValueError(f"Sheet {tab.title} contains a formula. Save a static copy with values.")
        yield tuple(cell.value for cell in row)


def cell_text(value):
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    return "" if value is None else str(value).strip()


def parse_day(value, date_format):
    if isinstance(value, date):
        return value.date() if isinstance(value, datetime) else value
    return datetime.strptime(cell_text(value), date_format).date()


def expected_keys(path, fields):
    delimiter = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = csv.DictReader(file, delimiter=delimiter, strict=True)
        if not set(fields).issubset(rows.fieldnames or ()):
            raise ValueError(f"Expected-key file must contain columns {fields}")
        result = set()
        for row in rows:
            key = tuple(cell_text(row[field]) for field in fields)
            if any(value.casefold() in MISSING for value in key) or key in result:
                raise ValueError("Expected-key file contains a missing or duplicate key")
            result.add(key)
        if not result:
            raise ValueError("Expected-key file has no rows")
        return result


def inspect(path, options, expected):
    with open_rows(path, options.encoding, options.delimiter, options.sheet) as raw_rows:
        rows = iter(raw_rows)
        for _ in range(options.header_row - 1):
            next(rows, ())
        fields = [cell_text(value) for value in next(rows, ())]
        while fields and not fields[-1]:
            fields.pop()
        if not fields or not any(fields):
            raise ValueError("Header not found")
        if len(set(fields)) != len(fields):
            raise ValueError("Header repeats a column name")
        columns = {field: i for i, field in enumerate(fields)}
        requested = set(options.required) | set(options.key)
        if options.date_column:
            requested.add(options.date_column)
        missing_columns = sorted(requested - columns.keys())
        if missing_columns:
            raise ValueError(f"Columns not found: {missing_columns}. Header: {fields}")

        empty = Counter()
        key_indexes = [columns[field] for field in options.key]
        n_rows = bad_width = duplicate = invalid_dates = incomplete_key = 0
        first = last = None
        seen = set()
        for values in rows:
            cells = [cell_text(value) for value in values]
            if not any(cells):
                continue
            n_rows += 1
            if path.suffix.lower() == ".xlsx" and len(cells) > len(fields):
                if not any(cells[len(fields):]):
                    cells = cells[:len(fields)]
            if len(cells) > len(fields) or (len(cells) != len(fields) and path.suffix.lower() != ".xlsx"):
                bad_width += 1
                continue
            cells += [""] * (len(fields) - len(cells))
            for field in requested:
                if cells[columns[field]].casefold() in MISSING:
                    empty[field] += 1
            if options.date_column:
                index = columns[options.date_column]
                try:
                    day = parse_day(values[index], options.date_format)
                except (ValueError, TypeError, IndexError):
                    invalid_dates += 1
                else:
                    first = day if first is None else min(first, day)
                    last = day if last is None else max(last, day)
                    cells[index] = day.isoformat()
            if key_indexes:
                key = tuple(cells[index] for index in key_indexes)
                if any(value.casefold() in MISSING for value in key):
                    incomplete_key += 1
                elif key in seen:
                    duplicate += 1
                else:
                    seen.add(key)
    date_check_failed = (
        options.expected_start is not None and first != options.expected_start
        or options.expected_end is not None and last != options.expected_end
    )
    expected_check = None
    if expected is not None:
        missing_keys = expected - seen
        expected_check = {
            "expected": len(expected),
            "missing": len(missing_keys),
            "extra": len(seen - expected),
            "missing_examples": sorted(missing_keys)[:20],
        }
    key_check_failed = expected_check is not None and (expected_check["missing"] or expected_check["extra"])
    has_issues = not n_rows or bool(bad_width or duplicate or invalid_dates or incomplete_key
                                    or empty or date_check_failed or key_check_failed)
    return {
        "path": str(path),
        "bytes": path.stat().st_size,
        "sha256": digest(path),
        "header": fields,
        "rows_including_malformed": n_rows,
        "malformed_width": bad_width,
        "missing_rows_by_requested_field": dict(sorted(empty.items())),
        "duplicate_keys": duplicate,
        "incomplete_keys": incomplete_key,
        "invalid_dates": invalid_dates,
        "date_min": first,
        "date_max": last,
        "expected_date_check_failed": date_check_failed,
        "expected_key_check": expected_check,
        "status": "needs_review" if has_issues else "structure_ok",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="action", required=True)
    prepare_parser = subcommands.add_parser("prepare")
    default_root = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local" / "share")) / "VKR" / "WIND"
    prepare_parser.add_argument("--root", type=Path, default=default_root)
    inspect_parser = subcommands.add_parser("inspect")
    inspect_parser.add_argument("files", nargs="+", type=Path)
    inspect_parser.add_argument("--encoding")
    inspect_parser.add_argument("--delimiter", choices=(",", ";", "\t"))
    inspect_parser.add_argument("--sheet")
    inspect_parser.add_argument("--header-row", type=int, default=1)
    inspect_parser.add_argument("--key", action="append", default=[])
    inspect_parser.add_argument("--required", action="append", default=[])
    inspect_parser.add_argument("--date-column")
    inspect_parser.add_argument("--date-format", default="%Y-%m-%d")
    inspect_parser.add_argument("--expected-start", type=date.fromisoformat)
    inspect_parser.add_argument("--expected-end", type=date.fromisoformat)
    inspect_parser.add_argument("--expected-keys", type=Path)
    options = parser.parse_args()
    if options.action == "prepare":
        result = prepare(options.root)
        print(json.dumps(result, ensure_ascii=True, indent=2))
        return 0
    if options.header_row < 1:
        parser.error("--header-row must be positive")
    if (options.expected_start or options.expected_end) and not options.date_column:
        parser.error("--expected-start and --expected-end require --date-column")
    if options.expected_keys and (not options.key or len(options.files) != 1):
        parser.error("--expected-keys requires --key and a single exported file")
    try:
        expected = expected_keys(options.expected_keys, options.key) if options.expected_keys else None
    except (OSError, UnicodeError, ValueError, csv.Error) as error:
        parser.error(str(error))
    results = []
    for path in options.files:
        try:
            results.append(inspect(path, options, expected))
        except (OSError, UnicodeError, ValueError, KeyError, csv.Error, BadZipFile) as error:
            results.append({"path": str(path), "status": "error", "reason": str(error)})
    print(json.dumps(results, ensure_ascii=True, indent=2, default=str))
    return 0 if all(result["status"] == "structure_ok" for result in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
