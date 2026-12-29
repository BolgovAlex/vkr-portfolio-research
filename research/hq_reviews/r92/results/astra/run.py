"""Запуск 48 независимых решений, таблиц и раздела ВКР из корня проекта"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import analysis
import chapter
import decision
import examples


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2,
                               allow_nan=False) + "\n", encoding="utf-8")


def table(path, records):
    with path.open("w", encoding="utf-8", newline="") as stream:
        if records:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)


def main(root, out):
    if root.resolve() != decision.ROOT:
        raise ValueError("repository root")
    out.mkdir(parents=True, exist_ok=False)
    requests = list(analysis.cases())
    evidence, rows, signals = analysis.evaluate(requests)
    report = analysis.summary(evidence, rows, signals)
    save(out / "proofs.json", evidence)
    table(out / "targets.csv", rows)
    table(out / "signals.csv", signals)
    probes = []
    for req, result in zip(requests, evidence, strict=True):
        if req["signal"] == "2019-01-31" and req["model"] == "H" and result["status"] == "OK":
            probes = list(examples.checks(req, result["answer"]))
    save(out / "checks.json", probes)
    report["isolated_checks"] = {item["case"]: item["status"] for item in probes}
    save(out / "summary.json", report)
    (out / "section.md").write_text(chapter.section(report, rows), encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
