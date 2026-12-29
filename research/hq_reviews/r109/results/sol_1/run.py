"""Повтор Sol 1 на опубликованных таблицах R109 без запуска цепочек."""

import csv
import gzip
import io
import json
import sys
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import budget_study
import phase_study
from inputs import read_ledger, read_orders
from phase_study import LIMIT_FIELDS
from report import chapter


REVISION = "d042b073f8d306273fe76b5fc277120c8381c998"
R109 = Path("research/hq_reviews/r109")
LEDGER = R109 / "shared/ledger.csv"
PREVIOUS = R109 / "shared/previous.csv"
ORDERS = R109 / "shared/orders.csv.gz"
MANIFEST = R109 / "sol_1.sha256"


def digest(path):
    if not path.is_file():
        raise ValueError(f"UNKNOWN: отсутствует {path.name}")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def manifest(repo):
    path = repo / MANIFEST
    manifest_hash = digest(path)
    entries = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        expected, separator, name = line.partition("  ")
        if not separator or len(expected) != 64 or name in entries:
            raise ValueError("STOP: неверная строка описи входов R109")
        entries[name] = expected
    return manifest_hash, entries


def verify(repo, entries, relative):
    file = repo / relative
    if digest(file) != entries.get(relative.as_posix()):
        raise ValueError(f"STOP: контрольная сумма не совпала для {relative}")
    return file


def write_csv(out, name, rows, fields=None):
    if fields is None:
        fields = tuple(rows[0])
    content = io.StringIO(newline="")
    writer = csv.DictWriter(content, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = content.getvalue().encode("utf-8")
    path = out / name
    if name.endswith(".gz"):
        with path.open("wb") as file, gzip.GzipFile(filename="", fileobj=file, mode="wb", mtime=0) as zipped:
            zipped.write(data)
    else:
        path.write_bytes(data)


def exact_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def result_tables(out, tables):
    for name, rows in tables.items():
        filename = "budget_steps.csv.gz" if name == "budget_steps" else f"{name}.csv"
        write_csv(out, filename, rows, LIMIT_FIELDS if name == "limits" else None)


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    artifact = dict(
        revision=REVISION, python="CPython 3.13.2",
        units=dict(nav="micro USD", slack="10 × micro USD", step="TEST", deficit_bps="phase NAV basis points"),
        scope=dict(data="SYNTHETIC_ONLY", market_run="STOP", realized_market_execution="UNKNOWN", verified_market_years=0),
    )
    try:
        manifest_hash, entries = manifest(repo)
        artifact["input_manifest_sha256"] = manifest_hash
        ledger = read_ledger(verify(repo, entries, LEDGER))
        previous = read_ledger(verify(repo, entries, PREVIOUS), previous=True)
        tables, phases = phase_study.analyze(ledger, previous)
        result_tables(out, tables)
        artifact.update(
            phase_status="OK", phase_analysis=phases,
            input_sha256={p.name: entries[p.as_posix()] for p in (LEDGER, PREVIOUS)},
        )
        orders = read_orders(verify(repo, entries, ORDERS), ledger)
        budget_tables, budgets = budget_study.analyze(ledger, orders)
        result_tables(out, budget_tables)
        artifact["input_sha256"][ORDERS.name] = entries[ORDERS.as_posix()]
        artifact.update(status="OK", budget_analysis=budgets)
        text = chapter(phases, budgets, tables | budget_tables, ledger)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        artifact.update(status=status, reason=str(error))
        text = f"# Лимиты на связанных счетах TEST\n\n{error}\n"
    (out / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2, default=exact_number) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(text, encoding="utf-8")
    return 0 if artifact["status"] == "OK" else 2


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    raise SystemExit(run(Path(sys.argv[1]), Path(sys.argv[2])))
