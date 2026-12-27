"""Повтор статической сверки R70 из закрепленной описи"""

import csv
import io
import json
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import accounts as a
import report


BASE = "1358088f23896d74c70a446abfb5559f983ca302"
R70 = "research/hq_reviews/r70"
ROLES = f"{R70}/role.sha256"
PIN = "26e5bfb0c2de236421ac0db6c58958096e04af3f27e336bff2bd12d0f11e6831"
FILES = {
    **{name: f"{R70}/archive/{name}.csv" for name in ("books", "daily", "positions", "signals")},
    "fields": f"{R70}/fields.csv",
    "r68": "research/hq_reviews/r68/shared/accounts.csv",
    "manifest": f"{R70}/archive/manifest.json",
}


def read_blob(root, relative):
    try:
        return (root / relative).read_bytes()
    except FileNotFoundError as error:
        raise a.Finding("UNKNOWN", relative, "Файл отсутствует") from error


def inputs(root):
    inventory = read_blob(root, ROLES)
    a.check(sha256(inventory).hexdigest() == PIN, ROLES, "Опись расходится с закрепленным SHA-256")
    expected = {}
    for line in inventory.decode("utf-8").splitlines():
        digest, relative = line.split(maxsplit=1)
        expected[relative] = digest
    hashes = {ROLES: PIN}
    contents = {}
    for name, relative in FILES.items():
        blob = read_blob(root, relative)
        digest = sha256(blob).hexdigest()
        a.check(digest == expected.get(relative), relative, "Файл расходится с закрепленным SHA-256")
        hashes[relative] = digest
        contents[name] = blob
    return contents, hashes


def tables_from(contents):
    tables = {}
    for name, blob in contents.items():
        if name != "manifest":
            reader = csv.DictReader(io.StringIO(blob.decode("utf-8"), newline=""))
            a.check(reader.fieldnames and len(reader.fieldnames) == len(set(reader.fieldnames)), FILES[name], "Повтор или отсутствие полей CSV")
            tables[name] = list(reader)
            a.check(all(None not in row and None not in row.values() for row in tables[name]), FILES[name], "Строка не соответствует заголовку CSV")
    return tables


def by_book(rows, *, archived):
    groups = defaultdict(list)
    for row in rows:
        model = row.get("model")
        a.check(model in a.MODELS, "model", "Книга вне утвержденного списка")
        if archived:
            year = a.count(row.get("year"), "year")
            a.check(year in a.YEARS, str(year), "Год вне утвержденного списка")
            key = year, model
        else:
            key = model
        groups[key].append(row)
    return groups


def only(rows, key):
    a.check(rows, key, "Нет строки описи", "UNKNOWN")
    a.check(len(rows) == 1, key, "Повтор строки описи")
    return rows[0]


def analyze(data):
    grouped = {name: by_book(rows, archived=name != "r68") for name, rows in data.items()}
    tables = {name: [] for name in ("accounts", "calendar", "drawdowns", "pairs", "versions")}
    books = {}
    issues = []
    matched_years, matched_versions = [], []
    for year in a.YEARS:
        for model in a.MODELS:
            key = year, model
            try:
                book = a.audit_book(
                    year, model, grouped["daily"][key], grouped["signals"][key], grouped["positions"][key],
                    only(grouped["books"][key], f"{year}/{model}/books"),
                    only(grouped["fields"][key], f"{year}/{model}/fields"),
                )
            except a.Finding as error:
                issues.append(error.details)
                tables["accounts"].append({"year": year, "model": model, "status": error.details["status"],
                                            "first_problem": error.details["key"]})
                continue
            books[key] = book
            tables["accounts"].append(book.summary)
            issues.extend(book.problems)
            for episode in book.episodes:
                tables["drawdowns"].append({"year": year, "model": model, **a.episode_fields(episode, tuple(book.path))})
        try:
            dates = a.common_calendar(books, year)
            pairs = [a.pair_row(year, left, right, books[year, left], books[year, right]) for left, right in a.PAIRS]
        except a.Finding as error:
            issues.append(error.details)
            continue
        matched_years.append(year)
        tables["calendar"].extend(dates)
        tables["pairs"].extend(pairs)

    for row in tables["pairs"]:
        same_pair = [other for other in tables["pairs"] if other["pair"] == row["pair"]]
        for name in ("nav_sign", "drawdown_gap_sign"):
            row[f"{name}_across_years"] = (
                "UNKNOWN" if len(same_pair) != len(a.YEARS)
                else "constant" if len({other[name] for other in same_pair}) == 1
                else "mixed"
            )

    for model in a.MODELS:
        try:
            book = books.get((2020, model))
            a.check(book is not None, f"2020/{model}/versions", "Нет пригодной архивной книги", "UNKNOWN")
            a.check(book.summary["status"] == "OK", f"2020/{model}/versions", "Есть дисбаланс архивного счета")
            current = a.current_path(grouped["r68"][model], model)
            tables["versions"].extend(a.compare_versions(book.path, current, model))
        except a.Finding as error:
            issues.append(error.details)
            continue
        matched_versions.append(model)
    return tables, issues, matched_years, matched_versions


def formatted(value):
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value else "0"
    if isinstance(value, date):
        return value.isoformat()
    return value


def output_csv(path, rows):
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        if columns:
            writer = csv.DictWriter(file, columns, lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: formatted(val) for key, val in row.items()} for row in rows)


def write_hashes(path, hashes):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items())), encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {
        "base_revision": BASE, "archive_static_admission": "GRANTED", "current_reference": "R68",
        "new_run_admission": "NOT_GRANTED", "current_2019_and_2021": "UNKNOWN", "current_2020_12_31": "UNKNOWN",
    }
    try:
        contents, hashes = inputs(root)
        metadata = json.loads(contents["manifest"])
        status.update(archive_base=metadata["base"], archive_schema=metadata["schema"],
                      archive_sources={year: {"git_blob": row[1], "sha256": row[2]}
                                       for year, row in metadata["sources"].items()})
        write_hashes(out / "inputs.sha256", hashes)
        tables, issues, years, models = analyze(tables_from(contents))
    except a.Finding as error:
        tables, issues, years, models = {}, [error.details], [], []
    for name, rows in tables.items():
        output_csv(out / f"{name}.csv", rows)
    state = "STOP" if any(item["status"] == "STOP" for item in issues) else "UNKNOWN" if issues else "OK"
    status.update(status=state, matched_archive_years=years, matched_r68_models=models,
                  archive_three_year_comparison="OK" if years == list(a.YEARS) else "UNKNOWN",
                  common_2020_version_comparison="OK" if models == list(a.MODELS) else "UNKNOWN",
                  issues=issues)
    (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True, default=formatted) + "\n",
                                    encoding="utf-8")
    (out / "section.md").write_text(report.section(tables, status), encoding="utf-8")
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(result["status"], "ARCHIVE_STATIC", "NOT_GRANTED_FOR_NEW_RUNS")
    sys.exit(0 if result["status"] == "OK" else 1)
