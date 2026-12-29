"""Фиксация решения по пакету и последующее сопоставление с R106."""

import csv
import json
import sys
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comparison
from report import section
from study import (
    ALLOCATION_FIELDS, BUY_FIELDS, MODELS, allocation_rows, order_counterexample, read_packets, study,
)


REVISION = "41c6a3e63de62241b6c69bc1e7a25a1d239f1636"
FROZEN_COMMIT = "c86d0e78080ff482f5746ad1690bca7b89b7d718"
R106 = Path("research/hq_reviews/r106")
R107 = Path("research/hq_reviews/r107")
PACKAGES = R106 / "shared/packages.csv"
SIGNALS = R106 / "shared/signals.csv"
PREFIXES = R106 / "results/sol_1/output/prefixes.csv"
MANIFEST = R107 / "sol_1.sha256"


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
            raise ValueError("STOP: неверная строка описи входов R107")
        entries[name] = expected
    return manifest_hash, entries


def verify(repo, entries, relative):
    file = repo / relative
    if digest(file) != entries.get(relative.as_posix()):
        raise ValueError(f"STOP: контрольная сумма не совпала для {relative}")
    return file


def write_csv(out, name, rows, fields):
    with (out / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def primary(repo, out, entries):
    packages = verify(repo, entries, PACKAGES)
    signals = verify(repo, entries, SIGNALS)
    packets, controls, active = read_packets(packages, signals)
    expected = {(model, step) for model in MODELS for step in range(600)}
    if packets.keys() != expected or sum(len(packet["rows"]) for packet in packets.values()) != 19_752:
        raise ValueError("STOP: не совпал ожидаемый размер пакетов или строк TEST")
    allocations, positions, checked = study(packets, controls)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out, "allocation.csv", allocation_rows(allocations), ALLOCATION_FIELDS)
    write_csv(out, "buys.csv", positions, BUY_FIELDS)
    return packets, active, allocations, positions, checked


def exact_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def run(repo, out, freeze_only=False):
    out.mkdir(parents=True, exist_ok=True)
    artifact = dict(
        revision=REVISION, frozen_commit=FROZEN_COMMIT, python="CPython 3.13.2",
        units=dict(price="cents", money="micro USD", slack="10 × micro USD", quantity="shares"),
        scope=dict(data="SYNTHETIC_ONLY", market_run="STOP", realized_execution="UNKNOWN",
                   verified_market_years=0, archive_upper_date_assumption="STOP"),
    )
    try:
        manifest_hash, entries = manifest(repo)
        artifact["input_manifest_sha256"] = manifest_hash
        packets, active, allocations, positions, checked = primary(repo, out, entries)
        artifact.update(
            primary_status="OK", certified_reduced_rows=checked,
            stored_purchase_rows=len(positions),
            input_sha256={p.name: entries[p.as_posix()] for p in (PACKAGES, SIGNALS)},
            primary_output_sha256={name: digest(out / name) for name in ("allocation.csv", "buys.csv")},
        )
        if freeze_only:
            return 0
        reference = verify(repo, entries, PREFIXES)
        artifact["input_sha256"][PREFIXES.name] = entries[PREFIXES.as_posix()]
        baseline = comparison.read_prefixes(reference)
        differences = comparison.compare_all(packets, allocations, baseline)
        example_rows, examples = comparison.examples(differences, packets, active, allocations)
        counter = order_counterexample()
        artifact.update(
            status="OK", comparison=comparison.summarize(differences), examples=examples, counterexample=counter,
        )
        chapter = section(artifact)
        write_csv(out, "comparison.csv", differences, tuple(differences[0]))
        write_csv(out, "examples.csv", example_rows, tuple(example_rows[0]))
        counter_rows = [
            {**record, "buys": " ".join(f"{key}={qty}" for key, qty in record["buys"].items())}
            for record in counter
        ]
        write_csv(out, "counterexample.csv", counter_rows, tuple(counter_rows[0]))
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        artifact.update(status=status, reason=str(error))
        chapter = f"# Максимальная очередь покупок\n\n{error}\n"
    (out / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2, default=exact_number) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(chapter, encoding="utf-8")
    return 0 if artifact["status"] == "OK" else 2


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if len(arguments) not in (2, 3) or arguments[2:] not in ([], ["--freeze-only"]):
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата> [--freeze-only]")
    raise SystemExit(run(Path(arguments[0]), Path(arguments[1]), freeze_only=len(arguments) == 3))
