"""Воспроизведение статической проверки шести учебных журналов"""

import csv
import hashlib
import io
import json
import sys
from copy import deepcopy
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from impact import analyze
from r97_sol3_book import InputIssue, claim_details, inspect_book, require
from r97_sol3_examples import examples
from r97_sol3_text import section


BASE = "f62772e1ec45a7e602487dc694c29220471c9a5c"
R97 = Path("research/hq_reviews/r97")
MANIFEST = R97 / "sol_3.sha256"
CALENDAR = Path("research/hq_reviews/r82/shared/calendar.csv")
YEARS = ("2019", "2021")
MODELS = ("H", "B", "M")
BOOKS = {(y, m): R97 / f"shared/{y}_{m}.json" for y in YEARS for m in MODELS}
LIMITS = (
    "Две учебные сетки США, вымышленные выпуски CUSIP.ZZ",
    "Расчет по сохраненным журналам R93 и по пятидневным изолированным примерам",
    "После последнего подтвержденного закрытия сроки и средства остаются UNKNOWN",
    "Новый адаптивный путь и парные результаты R97 остаются UNKNOWN до сборки штаба",
    "Рыночный прогон STOP, фактическое исполнение и денежная доступность UNKNOWN",
)


def _read(root, name):
    try:
        return (root / name).read_bytes()
    except FileNotFoundError as error:
        raise InputIssue(name.as_posix(), "INPUT_NOT_AVAILABLE", "UNKNOWN") from error


def _manifest(root):
    records = {}
    for line in _read(root, MANIFEST).decode("utf-8").splitlines():
        fields = line.split()
        require(len(fields) == 2, MANIFEST.as_posix(), "INVALID_HASH_ROW")
        digest, raw = fields
        name = Path(raw)
        require(name not in records and len(digest) == 64 and
                all(x in "0123456789abcdef" for x in digest), MANIFEST.as_posix(), "INVALID_HASH_ENTRY")
        records[name] = digest
    needed = {CALENDAR, *BOOKS.values()}
    require(needed <= records.keys(), MANIFEST.as_posix(), "INCOMPLETE_HASH_MANIFEST")
    return {name: records[name] for name in sorted(needed)}


def _verified(root, name, hashes):
    raw = _read(root, name)
    require(hashlib.sha256(raw).hexdigest() == hashes[name], name.as_posix(), "SHA256_MISMATCH")
    return raw


def _calendars(blob):
    with io.StringIO(blob.decode("utf-8")) as source:
        rows = list(csv.DictReader(source, strict=True))
    days, signals = {}, {}
    for year in YEARS:
        trading = [r for r in rows if r["year"] == year and r["trading"] == "1"]
        initial = f"{int(year) - 1}-12-31"
        require(bool(trading) and trading[0]["date"] == initial, CALENDAR.as_posix(), "MISSING_YEAR_START")
        days[year] = tuple(r["date"] for r in trading[1:])
        signals[year] = tuple(r["date"] for r in trading if r["signal"] == "1")
    return days, signals


def _book_tables(book):
    key = {"year": book.year, "model": book.model}
    claims = [{**key, **r} for _, r in sorted(claim_details(book).items(), key=lambda p: (p[0][1], p[0][0]))]
    daily = []
    for stamp, day in book.days.items():
        daily.append({**key, "date": stamp, **{f"{k}_micro": v for k, v in day.amounts().items()},
                      "ending_open_keys": len(day.open), "earned_keys": len(day.earned), "paid_keys": len(day.paid),
                      "released_keys": len(day.released)})
    final = daily[-1]
    peak = max(row["unavailable_micro"] for row in daily)
    at_peaks = [row for row in daily if row["unavailable_micro"] == peak]
    balance = {
        **key, "through": book.through, "days": len(daily), "signals": len(book.signals), "claims": len(claims),
        "zero_claims": sum(r["amount_micro"] == 0 for r in claims),
        "earned_total_micro": sum(row["earned_micro"] for row in daily),
        "paid_total_micro": sum(row["paid_micro"] for row in daily),
        "end_open_micro": final["open_micro"], "end_unavailable_micro": final["unavailable_micro"],
        "end_cumulative_released_micro": final["cumulative_released_micro"],
        "max_open_micro": max(row["open_micro"] for row in daily), "peak_unavailable_micro": peak,
        "peak_first_date": at_peaks[0]["date"], "peak_last_date": at_peaks[-1]["date"],
        "peak_dates": len(at_peaks),
        "open_at_first_peak_micro": at_peaks[0]["open_micro"],
        "paid_at_first_peak_micro": at_peaks[0]["paid_micro"],
        "positive_unreleased_at_through": sum(r["amount_micro"] > 0 and r["available_open"] is None for r in claims),
    }
    return balance, daily, claims


def _write_csv(out, name, rows):
    if not rows:
        return
    with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _static_baselines(root, tables, errors):
    hashes, identities = {}, []
    try:
        hashes = _manifest(root)
        calendar, expected_signals = _calendars(_verified(root, CALENDAR, hashes))
    except InputIssue as error:
        errors["calendar_or_manifest"] = {"status": error.status, **error.issue}
        return hashes, identities
    except (UnicodeError, csv.Error, KeyError) as error:
        errors["calendar_or_manifest"] = {"status": "STOP", "key": "calendar_or_manifest",
                                          "reason": type(error).__name__}
        return hashes, identities
    for key, name in BOOKS.items():
        try:
            path = json.loads(_verified(root, name, hashes))
            book = inspect_book(path)
            require((book.year, book.model) == key and tuple(book.days) == calendar[book.year]
                    and book.signals == expected_signals[book.year], name.as_posix(), "CALENDAR_OR_BOOK_MISMATCH")
            r = analyze(path, deepcopy(path))
            require(r["status"] == "OK" and all(v in (None, 0) for v in r["totals"].values()),
                    name.as_posix(), "BASE_IDENTITY_COMPARISON_FAILED")
        except InputIssue as error:
            errors[name.as_posix()] = {"status": error.status, **error.issue}
            continue
        except (json.JSONDecodeError, UnicodeError) as error:
            errors[name.as_posix()] = {"status": "STOP", "key": name.as_posix(), "reason": type(error).__name__}
            continue
        balance, daily, claims = _book_tables(book)
        tables["baseline_books"].append(balance)
        tables["baseline_days"].extend(daily)
        tables["baseline_claims"].extend(claims)
        identities.append({"year": book.year, "model": book.model, "status": "OK",
                           "through": book.through, **r["totals"]})
    return hashes, identities


def main(root, out):
    out.mkdir(parents=True, exist_ok=True)
    names = ("baseline_books", "baseline_days", "baseline_claims",
             "isolated_summary", "isolated_days", "isolated_claims")
    tables = {name: [] for name in names}
    errors = {}
    hashes, identities = _static_baselines(root, tables, errors)
    for name, left, right in examples():
        r = analyze(left, right)
        if r["status"] != "OK":
            errors[name] = {"status": r["status"], "issues": r["issues"]}
            continue
        prefix = {"case": name, "model": r["model"]}
        tables["isolated_summary"].append({**prefix, "through": r["through"], **r["totals"]})
        tables["isolated_days"].extend({**prefix, **row} for row in r["rows"])
        tables["isolated_claims"].extend({**prefix, **row} for row in r["claim_rows"])
    for name, rows in tables.items():
        _write_csv(out, name, rows)
    status = "STOP" if any(r["status"] == "STOP" for r in errors.values()) else "UNKNOWN" if errors else "OK"
    content = {
        "role": "sol_3", "status": status, "base_commit": BASE,
        "input_sha256": {name.as_posix(): digest for name, digest in hashes.items()},
        "baseline_identity": identities, "baseline_books": tables["baseline_books"],
        "isolated_examples": tables["isolated_summary"],
        "rows_written": {name + ".csv": len(rows) for name, rows in tables.items()},
        "limits": LIMITS,
        "scope_status": {"adaptive_comparison": "UNKNOWN", "real_payments": "UNKNOWN", "market_replay": "STOP"},
        "issues": errors,
    }
    (out / "summary.json").write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(tables, errors), encoding="utf-8")
    return 2 if status == "STOP" else 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("python3.13 -I -B run.py REPOSITORY OUTPUT")
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
