"""Воспроизводимый результат R69, Сол 3, CPython 3.13"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter
from chapter import section
from examples import example_rows, validate_controls
from study import analyze, require


BASE_SHA = "126d30812db1de4948be44498aca8fe1b5fd90ee"
ANNUAL_SHA = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, name = line.split("  ", 1)
        require(sha256((root / name).read_bytes()).hexdigest() == expected, name)


def read_rows(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def run(root, out):
    verify_inputs(root)
    raw = (root / adapter.MANIFEST_PATH).read_bytes()
    require(sha256(raw).hexdigest() == adapter.MANIFEST_SHA256, adapter.MANIFEST_PATH)
    manifest = json.loads(raw)
    require(manifest["status"] == "NOT_GRANTED", "control admission")
    validations = validate_controls(root, manifest)
    synthetic = example_rows()
    shared = root / "research/hq_reviews/r68/shared"
    base = [read_rows(shared / f"{name}.csv") for name in ("accounts", "batches", "dividends", "lots")]
    paths, thresholds, switches, events, report = analyze(*base, manifest)
    report.update(base_sha=BASE_SHA, annual_source_sha=ANNUAL_SHA, slices_sha256=adapter.MANIFEST_SHA256,
                  control_validation_rows=len(validations), control_result="UNKNOWN", control_admission="NOT_GRANTED",
                  strict_event_source_status="STOP", actual_payment="UNKNOWN", actual_spendability="UNKNOWN")

    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("delays", paths), ("thresholds", thresholds), ("crossings", switches),
                       ("scenario_events", events), ("validation", validations), ("synthetic", synthetic)):
        write_rows(out / f"{name}.csv", rows)
    (out / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                      encoding="utf-8")
    (out / "section.md").write_text(section(report, paths, thresholds, switches, synthetic), encoding="utf-8")
    lines = [f"{sha256(path.read_bytes()).hexdigest()}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
