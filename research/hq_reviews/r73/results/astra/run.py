"""Воспроизведение R73 Astra только на искусственных входах"""

import csv
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import examples
import report
from binding import check_versions, digest, require

BASE = "2e37827873a9844e8678d87b75c321373ab1b54d"
PREFIX = Path("research/hq_reviews/r73")
INPUT_SHA = "5f4a0c97f64166145fd7bef61e20377cf5501cf3c0de3fa6c6650df0e555bc3e"


def inputs(root):
    manifest = HERE / "inputs.sha256"
    require(digest(manifest) == INPUT_SHA, "изменена опись Astra")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        sha, filename = line.split("  ")
        require(digest(root / filename) == sha, "конфликт SHA-256 " + filename)
    return root / PREFIX


def write(path, text):
    path.write_text(text.rstrip() + "\n", encoding="utf-8", newline="\n")


def document(path, data):
    write(path, json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2))


def table(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(root, out):
    src = inputs(root)
    if out.exists():
        raise FileExistsError(out)
    points, failures, files = check_versions(src)
    targets = examples.targets()
    changes = examples.changes(targets)
    holds = examples.holds()
    boundaries = examples.equalities()
    success, unknown, stop = examples.examples()
    section = report.section(targets, changes, holds, points, failures)
    figure = report.figure(holds)
    out.mkdir(parents=True)
    for name, rows in (("targets", targets), ("rounding", changes), ("holding", holds),
                       ("equalities", boundaries), ("geometry", points), ("conflicts", failures)):
        table(out / (name+".csv"), rows)
    for bp, manifest in files.items():
        write(out / f"files_{bp}.sha256", manifest)
    document(out / "example.json", success)
    document(out / "exceptions.json", [unknown, stop])
    document(out / "summary.json", dict(
        base=BASE, role="astra", task="US_FEES_R73", input_manifest_sha256=INPUT_SHA,
        status="OK", scope="SYNTHETIC_ONLY", rates_bp=[3, 10], solver_calls=0,
        numerical_searches=0, trading_runs=0, full_certificate=False,
        targets=len(targets), holdings=len(holds), versions=len(points),
        expected_rejections=len(failures), assembly_files_each=len(files[3].splitlines()),
        s01_remaining=dict(status="UNKNOWN", reason="нет общей сверки конфигураций"),
        annual_effect=dict(status="UNKNOWN", reason="есть только искусственные примеры"),
        annual_run=dict(status="STOP", reason="нет допуска на годовой расчет")))
    write(out / "figure.svg", figure)
    write(out / "section.md", section)
    write(out / "sha256.txt", "\n".join(f"{digest(p)}  {p.name}" for p in sorted(out.iterdir())))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
