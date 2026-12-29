"""Фиксация обоих правил и сопоставление на пакетах TEST."""

import csv
import json
import sys
from hashlib import file_digest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import comparison
from report import section
from study import MODELS, OUTPUT_FIELDS, outcome_rows, read_packets, study


REVISION = "4ec07aa85de147d61ef600b8871ab3138ecef435"
FROZEN_COMMIT = "6b433f7e6ba096e3ac3be9e76123d21a079eeb16"
R106 = Path("research/hq_reviews/r106")
R108 = Path("research/hq_reviews/r108")
R107_RESULTS = Path("research/hq_reviews/r107/results/sol_1/output")
R107_ALLOC = R107_RESULTS / "allocation.csv"
R107_BUYS = R107_RESULTS / "buys.csv"
PACKAGES = R106 / "shared/packages.csv"
SIGNALS = R106 / "shared/signals.csv"
MANIFEST = R108 / "sol_1.sha256"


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
            raise ValueError("STOP: неверная строка описи входов R108")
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
    joint, fixed, checked = study(packets, controls)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out, "allocation.csv", outcome_rows(joint), OUTPUT_FIELDS)
    write_csv(out, "baseline.csv", outcome_rows(fixed), OUTPUT_FIELDS)
    return packets, active, joint, fixed, checked


def run(repo, out, freeze_only=False):
    out.mkdir(parents=True, exist_ok=True)
    artifact = dict(
        revision=REVISION, frozen_commit=FROZEN_COMMIT, python="CPython 3.13.2",
        units=dict(price="cents", money="micro USD", slack="10 × micro USD", quantity="shares"),
        scope=dict(data="SYNTHETIC_ONLY", market_run="STOP", realized_execution="UNKNOWN", verified_market_years=0),
    )
    try:
        manifest_hash, entries = manifest(repo)
        artifact["input_manifest_sha256"] = manifest_hash
        packets, active, joint, fixed, checked = primary(repo, out, entries)
        artifact.update(
            primary_status="OK", certified_reduced_rows=checked,
            input_sha256={p.as_posix(): entries[p.as_posix()] for p in (PACKAGES, SIGNALS)},
            primary_output_sha256={name: digest(out / name) for name in ("allocation.csv", "baseline.csv")},
        )
        if freeze_only:
            return 0
        reference = comparison.read_reference(verify(repo, entries, R107_ALLOC), verify(repo, entries, R107_BUYS))
        artifact["input_sha256"].update({p.as_posix(): entries[p.as_posix()] for p in (R107_ALLOC, R107_BUYS)})
        edges = comparison.verify_edges(reference, joint, fixed)
        rows = comparison.compare_all(packets, joint, fixed)
        grouped = comparison.summarize(rows)
        groups = list(comparison.group_rows(grouped))
        example_rows, examples = comparison.rescue_examples(rows, packets, active, joint)
        counter = comparison.counterexample()
        artifact.update(
            status="OK", verified_edges=edges, comparison=grouped, examples=examples, counterexample=counter,
        )
        chapter = section(artifact)
        write_csv(out, "comparison.csv", rows, tuple(rows[0]))
        write_csv(out, "groups.csv", groups, tuple(groups[0]))
        write_csv(out, "examples.csv", example_rows, tuple(example_rows[0]))
        counter_rows = [
            dict(rule=name, **(answer | {
                "required": json.dumps(answer["required"], separators=(",", ":")),
                "buys": json.dumps(answer["buys"], sort_keys=True, separators=(",", ":")),
            }))
            for name, answer in counter["outcomes"].items()
        ]
        write_csv(out, "counterexample.csv", counter_rows, tuple(counter_rows[0]))
    except ValueError as error:
        status = "UNKNOWN" if str(error).startswith("UNKNOWN") else "STOP"
        artifact.update(status=status, reason=str(error))
        chapter = f"# Покупки при бюджете подтверждений\n\n{error}\n"
    (out / "summary.json").write_text(
        json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    (out / "section.md").write_text(chapter, encoding="utf-8")
    return 0 if artifact["status"] == "OK" else 2


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if len(arguments) not in (2, 3) or arguments[2:] not in ([], ["--freeze-only"]):
        raise SystemExit("Использование: run.py <корень репозитория> <каталог результата> [--freeze-only]")
    raise SystemExit(run(Path(arguments[0]), Path(arguments[1]), freeze_only=len(arguments) == 3))
