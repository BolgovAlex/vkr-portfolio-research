"""Статическая сверка ценовых лимитов трех архивных стартов и двух версий 2020"""

import csv
import json
import sys
from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from archive_execution import prepare_archive
from limit_stats import analyze_limits
from section import render_section
from versions import compare_versions


BASE_SHA = "1358088f23896d74c70a446abfb5559f983ca302"
HQ = Path("research/hq_reviews")
ROUND = HQ / "r70"
ARCHIVE = ROUND / "archive"
CURRENT = HQ / "r68/shared"
PIN = "26e5bfb0c2de236421ac0db6c58958096e04af3f27e336bff2bd12d0f11e6831"
ARCHIVE_TABLES = ("orders.csv", "fills.csv", "packets.csv", "daily.csv", "books.csv")
CURRENT_TABLES = ("orders.csv", "batches.csv", "accounts.csv")


def sha_file(file):
    return sha256(file.read_bytes()).hexdigest()


def read_inputs(root):
    pin_file = root / ROUND / "role.sha256"
    if sha_file(pin_file) != PIN:
        raise ValueError("Хеш описи входов расходится с ревизией выдачи")
    pins = {}
    for line in pin_file.read_text(encoding="utf-8").splitlines():
        content_hash, path = line.split(maxsplit=1)
        pins[path] = content_hash

    used = {}
    inputs = {}
    relatives = (
        *(ARCHIVE / name for name in ARCHIVE_TABLES),
        ROUND / "fields.csv",
        *(CURRENT / name for name in CURRENT_TABLES),
        ARCHIVE / "manifest.json",
    )
    for relative in relatives:
        path = root / relative
        name = relative.as_posix()
        checksum = pins[name]
        if sha_file(path) != checksum:
            raise ValueError(f"Хеш входа расходится с описью {name}")
        used[name] = {"sha256": checksum}
        if relative.suffix == ".csv":
            with path.open(encoding="utf-8", newline="") as stream:
                inputs[relative] = list(csv.DictReader(stream))
            used[name]["rows"] = len(inputs[relative])

    archives = json.loads((root / ARCHIVE / "manifest.json").read_bytes())
    for name in ARCHIVE_TABLES:
        if archives["files"][name] != used[(ARCHIVE / name).as_posix()]:
            raise ValueError(f"Архивная опись расходится с выданной таблицей {name}")
    sources = {
        year: {"archive": archive, "git_blob": blob, "sha256": checksum}
        for year, (archive, blob, checksum) in archives["sources"].items()
    }
    return inputs, {
        "input_revision": BASE_SHA,
        "role_manifest_sha256": PIN,
        "archive_source_revision": archives["base"],
        "archive_schema_revision": archives["schema"],
        "archived_source_metadata": sources,
        "checked_files": used,
    }


def prepare_pinned_archive(inputs):
    orders, fills, packets, daily, books = (inputs[ARCHIVE / name] for name in ARCHIVE_TABLES)
    return prepare_archive(orders, fills, packets, daily, books, inputs[ROUND / "fields.csv"])


def encode_exact(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неподдерживаемый тип {type(value)}")
    if value.denominator == 1:
        return value.numerator
    return str(value)


def write_json(path, payload):
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=encode_exact)
    path.write_text(data + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"Нет строк результата {path.name}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, output):
    if output.exists():
        raise FileExistsError("Для повтора укажите новый каталог")

    inputs, provenance = read_inputs(root)
    execution, calendars, initial = prepare_pinned_archive(inputs)
    limits = analyze_limits(execution, initial, calendars)
    versions = compare_versions(execution, calendars, *(inputs[CURRENT / name] for name in CURRENT_TABLES))
    section = render_section(limits, versions)
    output.mkdir(parents=True)
    for name, rows in {"execution.csv": execution, **limits["rows"], **versions["rows"]}.items():
        write_csv(output / name, rows)
    write_json(output / "inputs.json", provenance)
    write_json(output / "status.json", {
        "archive": limits["summary"],
        "archived_book_source_status": {
            f"{row['year']}/{row['model']}": row["status"] for row in inputs[ARCHIVE / "books.csv"]
        },
        "comparison_2020": versions["summary"],
        "actual_execution": "UNKNOWN",
        "execution_after_limit": "UNKNOWN",
        "missing_archive_fill_outcome_and_reason": "UNKNOWN",
        "new_version_2019_2021": "NOT_GRANTED",
        "new_trading_and_counterfactual_engine": "STOP",
    })
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.root, args.output)
