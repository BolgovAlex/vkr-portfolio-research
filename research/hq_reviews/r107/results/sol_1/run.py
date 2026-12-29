"""Фиксация решения R107 по исходному пакету."""

import csv
import sys
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from study import ALLOCATION_FIELDS, BUY_FIELDS, MODELS, allocation_rows, read_packets, study


REVISION = "41c6a3e63de62241b6c69bc1e7a25a1d239f1636"
R106 = Path("research/hq_reviews/r106")
R107 = Path("research/hq_reviews/r107")
PACKAGES = R106 / "shared/packages.csv"
SIGNALS = R106 / "shared/signals.csv"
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


def run(repo, out):
    _, entries = manifest(repo)
    primary(repo, out, entries)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    run(Path(sys.argv[1]), Path(sys.argv[2]))
