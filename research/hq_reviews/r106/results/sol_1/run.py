"""Повтор Sol 1 на двух зафиксированных таблицах R106."""

import csv
import json
import sys
from fractions import Fraction
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from report import section
from study import MODELS, MODES, analyze, examples, read_packets, summarize_mode, summarize_pairs


REVISION = "5560732d81101d50be68f4248427688fbb1d0b02"
R106 = Path("research/hq_reviews/r106")
PACKAGES = R106 / "shared/packages.csv"
SIGNALS = R106 / "shared/signals.csv"
MANIFEST = R106 / "sol_1.sha256"
PREFIX_FIELDS = ("model", "step", "mode", "status", "keep", "released")


def digest(path):
    if not path.is_file():
        raise ValueError(f"UNKNOWN: отсутствует {path.name}")
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read_verified(repo):
    manifest = repo / MANIFEST
    manifest_hash = digest(manifest)
    entries = dict(
        (name, value) for value, name in (line.split(maxsplit=1) for line in manifest.read_text().splitlines())
    )
    hashes = {}
    for relative in (PACKAGES, SIGNALS):
        actual = digest(repo / relative)
        if entries.get(relative.as_posix()) != actual:
            raise ValueError(f"STOP: контрольная сумма не совпала для {relative}")
        hashes[relative.name] = actual
    return manifest_hash, hashes


def write_csv(out, name, rows, fields=None):
    if fields is None:
        fields = tuple(rows[0])
    with (out / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def exact_number(value):
    if isinstance(value, Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def summary(details, pairs):
    return dict(
        cases=len(details), source_packages=len(pairs),
        by_model={m: {
            mode: summarize_mode([row for row in details if row["model"] == m and row["mode"] == mode])
            for mode in MODES
        } for m in MODELS},
        by_mode={mode: summarize_mode([row for row in details if row["mode"] == mode]) for mode in MODES},
        compare_by_model={m: summarize_pairs([row for row in pairs if row["model"] == m]) for m in MODELS},
        compare_all=summarize_pairs(pairs),
    )


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    artifact = dict(
        revision=REVISION, python="CPython 3.13.2",
        units=dict(price="cents", money="micro USD", slack="10 × micro USD", quantity="shares"),
        scope=dict(data="SYNTHETIC_ONLY", market_run="STOP", realized_execution="UNKNOWN", verified_market_years=0),
    )
    try:
        manifest_hash, hashes = read_verified(repo)
        artifact.update(input_manifest_sha256=manifest_hash, input_sha256=hashes)
        packets, controls, active = read_packets(repo / PACKAGES, repo / SIGNALS)
        expected = {(model, step) for model in MODELS for step in range(600)}
        if packets.keys() != expected or sum(len(packet["rows"]) for packet in packets.values()) != 19_752:
            raise ValueError("STOP: не совпал ожидаемый размер пакетов или строк TEST")
        details, pairs = analyze(packets, controls)
        example_rows, example_summary = examples(packets, active, details, pairs)
        artifact.update(status="OK", **summary(details, pairs), examples=example_summary)
        chapter = section(artifact, example_rows)
        write_csv(out, "prefixes.csv", details, PREFIX_FIELDS)
        write_csv(out, "frontiers.csv", details)
        write_csv(out, "mode_comparison.csv", pairs)
        write_csv(out, "examples.csv", example_rows)
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        artifact.update(status=status, reason=str(error))
        chapter = f"# Максимальный префикс покупок\n\n{error}\n"
    (out / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2, default=exact_number) + "\n",
        encoding="utf-8",
    )
    (out / "section.md").write_text(chapter, encoding="utf-8")
    return 0 if artifact["status"] == "OK" else 2


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата>")
    raise SystemExit(run(Path(sys.argv[1]), Path(sys.argv[2])))
