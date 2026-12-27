"""Опись ключей для подготовки. Внешние цены, суммы по бумагам и счета не передаются"""
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HQ.parents[1]
FIELDS = {
    "sessions": "signal,date",
    "universe": "signal,security_id,active,ordinal",
    "windows": "signal,execution,end,sessions,active,known,daily_keys",
    "marks": "signal,security_id,active,ordinal,next_session,admission,strict_status,nominal_mark_admitted,mark_status",
    "closes": "signal,date,security_id,cash_failure,basis_failure,admissible",
    "execution": "signal,date,security_id,cash_failure,basis_failure,admissible",
    "coverage": "signal,date,security_id,event_rows,source_observation",
    "events": "signal,date,security_id,event_type,source_status,scheduled_date,basis_failure,cash_failure,usability",
    "splits": "signal,date,security_id,event_type,scheduled_date,basis_failure,cash_failure,usability",
    "off_grid_events": "signal,date,security_id,event_type,scheduled_date,basis_failure,cash_failure,usability",
    "settlements": "sale_date,settlement_t_plus_2,first_open_on_or_after,first_open_strictly_after,actual_cash_available",
}


def save(folder, name, columns, rows):
    dst = folder / (name + ".csv")
    with dst.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns.split(","), extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({c: row[c] for c in writer.fieldnames})
    return sha256(dst.read_bytes()).hexdigest()


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=False)
    sources = {}
    with (HQ / "r58/inputs/manifest.csv").open(newline="", encoding="utf-8") as manifest:
        for record in csv.DictReader(manifest):
            file = ROOT / record["path"]
            key = file.stem
            if key not in FIELDS or HQ / "r25" not in file.parents:
                continue
            if key in sources or sha256(file.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError(key)
            with file.open(newline="", encoding="utf-8") as stream:
                checksum = save(folder, key, FIELDS[key], csv.DictReader(stream))
            sources[key] = {"input": record["path"], "sha256": record["sha256"], "output": checksum}
    if set(sources) != set(FIELDS):
        raise ValueError("coverage")
    plan = HQ / "r61/scenario.json"
    checksum = save(folder, "conditional", "signal,date,security_id,scheduled,scenario",
                    json.loads(plan.read_bytes())["rows"])
    sources["conditional"] = {"input": plan.relative_to(ROOT).as_posix(),
                              "sha256": sha256(plan.read_bytes()).hexdigest(), "output": checksum}
    (folder / "sources.json").write_text(json.dumps(sources, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("MATCH 11 sources from R58 and 1 map of conditions")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
