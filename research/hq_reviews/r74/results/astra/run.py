"""Воспроизведение R74 Astra. Исходы вымышлены и независимы от календаря"""

from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import analysis_m04 as analysis
from analysis_m04 import check
import report

BASE = "8666133aded17469ccb5cfc4042db693983c1108"
PREFIX = Path("research/hq_reviews/r74")
INPUT_SHA = "64403509bb2bd673744a361cd3cfd6989a79d11362b358c1a0bfaaa4632ab7e6"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs(root):
    manifest = HERE / "inputs.sha256"
    check(digest(manifest) == INPUT_SHA, "изменена опись Astra")
    for line in manifest.read_text(encoding="utf-8").splitlines():
        sha, filename = line.split("  ")
        check(digest(root / filename) == sha, "конфликт SHA-256 " + filename)
    return root / PREFIX


def static_calendar(path):
    # Проверяется только статус описи. Никаких соединений с исходами
    with path.open(encoding="utf-8", newline="") as stream:
        counts = Counter((r["stage"], r["authorization"]) for r in csv.DictReader(stream))
    check(counts == {("prefix", "NOT_GRANTED"): 18, ("year", "NOT_GRANTED"): 108},
          "другая версия календаря или допуска")
    return dict(authorization="NOT_GRANTED", slots=sum(counts.values()), used=0)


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
    calendar = static_calendar(src/"m04/calendar.csv")
    cases = analysis.classification()
    distances = analysis.variation()
    bounds = analysis.boundaries()
    stops = analysis.stops()
    success, *exceptions = analysis.calls()
    count = {}
    for key, state in (("complete", "OK"), ("partial", "UNKNOWN")):
        tally = Counter(row["verdict"] for row in cases if row["point_status"] == state)
        count[key] = {v: tally[v] for v in ("PASS", "FAIL", "UNKNOWN")}
    summary = dict(base=BASE, role="astra", protocol="US_2020_M04_JOINT_01",
                   input_manifest_sha256=INPUT_SHA, status="OK", scope=analysis.SYNTHETIC,
                   calendar=calendar, cases=len(cases), classification=count,
                   nonempty_groups=len(distances), working_weights=list(map(str, analysis.WEIGHTS)),
                   alternative_weights="ANALYTICAL_ONLY", solver_commands=0, trading_runs=0,
                   market_outcomes={"status": "UNKNOWN", "reason": "нет допущенных годовых исходов"},
                   annual_run={"status": "STOP", "reason": "NOT_GRANTED"})
    section = report.section(count, distances, cases, stops, bounds)
    figure = report.figure(distances, cases)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in (("classification", cases), ("variation", distances),
                       ("boundaries", bounds), ("stops", stops)):
        table(out / (name+".csv"), rows)
    document(out / "example.json", success)
    document(out / "exceptions.json", exceptions)
    document(out / "summary.json", summary)
    write(out / "section.md", section)
    write(out / "figure.svg", figure)
    write(out / "sha256.txt", "\n".join(f"{digest(p)}  {p.name}" for p in sorted(out.iterdir())))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    main(Path(sys.argv[1]), Path(sys.argv[2]))
