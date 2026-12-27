"""Повтор статической проверки R71 Сол 3 на CPython 3.13"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from calendar_audit import Calendar, UNKNOWN, conditional_rows, layouts, require, settlement_rows
from chapter import section
from examples import cash_examples, example, role_cases


BASE_SHA = "bd144384d1506ffce6287478e3f6e1db682e765a"
R71 = Path("research/hq_reviews/r71")
LAYOUTS = ("windows", "sessions", "universe", "coverage", "events", "splits", "off_grid_events",
           "settlements", "conditional", "closes", "execution")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, relative = line.split("  ", 1)
        require(sha(root / relative) == expected, relative)


def read_rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_rows(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        table = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def analyze(root):
    base = root / R71
    layout_path = base / "layout"
    published = json.loads((layout_path / "sources.json").read_bytes())
    tables = {}
    for name in LAYOUTS:
        path = layout_path / f"{name}.csv"
        require(sha(path) == published[name]["output"], name)
        tables[name] = read_rows(path)
    calendar = Calendar(tables["windows"], tables["sessions"], read_rows(base / "factors/scale.csv"))
    calendar_events, coverage, events, closes, execution, off_grid = layouts(calendar, tables)
    conditions = conditional_rows(calendar, tables["conditional"], events, closes, execution)
    settlements = settlement_rows(calendar, tables["settlements"])
    sample = example()
    require(sample["response"]["status"] == "OK", "synthetic example")
    phases, cash_errors = cash_examples(calendar, sample["response"]["claims"])
    report = dict(assignment_sha=BASE_SHA, start=calendar.signals[0], end=calendar.days[-1], marks=len(calendar.days) + 1,
                  sessions=len(calendar.days), signals=len(calendar.signals), regimes=3,
                  coverage_keys=sum(r["covered_keys"] for r in coverage), no_source_rows=sum(r["no_source_rows"] for r in coverage),
                  observed_event_keys=len(events), event_source_stop=sum(r["usability"] == "STOP" for r in calendar_events),
                  event_close_flag_conflicts=sum(r["event_close_flag_status"] == "STOP" for r in calendar_events),
                  split_projections=sum(r["separate_split_projection"] for r in calendar_events), off_grid_source_rows=off_grid,
                  origins_on_signal=sum(r["origin_on_signal"] for r in calendar_events),
                  origins_on_next_close=sum(r["origin_on_next_close"] for r in calendar_events),
                  payments_on_origin=sum(r["payment_on_origin"] for r in calendar_events),
                  payments_on_signal=sum(r["payment_on_signal"] for r in calendar_events),
                  payments_on_next_close=sum(r["payment_on_next_close"] for r in calendar_events),
                  payments_rolled_to_next_session=sum(r["plan_calendar_status"] == "NEXT_SESSION" for r in calendar_events),
                  payments_without_later_open=sum(r["model_payment_close"] is not None and r["model_first_open_after_payment"] is None
                                                  for r in calendar_events),
                  payments_without_later_funding_signal=sum(r["model_funding_signal_status"] == "OUTSIDE_SCHEDULE"
                                                            for r in calendar_events),
                  scheduled_outside_horizon=sum(r["plan_calendar_status"] == "OUTSIDE_HORIZON" for r in calendar_events),
                  schedule_unknown=sum(r["plan_calendar_status"] == UNKNOWN for r in calendar_events),
                  schedule_conflicts=sum(r["plan_calendar_status"] == "STOP" for r in calendar_events),
                  conditional_keys=len(conditions), conditional_key_checks_ok=sum(r["date_dependency_status"] == "OK" for r in conditions),
                  settlement_rows=len(settlements), settlement_exchange_proxy_stop=sum(r["substitution_status"] == "STOP" for r in settlements),
                  settlement_plan_unknown=sum(r["source_settlement_t_plus_2"] == UNKNOWN for r in settlements),
                  settlement_strict_open_unobserved=sum(r["strictly_after_calendar_status"] == "OUTSIDE_HORIZON" for r in settlements),
                  account_admission="NOT_GRANTED", actual_payment=UNKNOWN, actual_spendability=UNKNOWN, annual_risk=UNKNOWN)
    artifacts = dict(events=calendar_events, coverage=coverage, conditional=conditions, settlements=settlements,
                     synthetic_cases=role_cases(), cash_phases=phases, cash_errors=cash_errors)
    return report, artifacts, sample


def run(root, out):
    verify_inputs(root)
    report, tables, example = analyze(root)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_rows(out / f"{name}.csv", rows)
    write_json(out / "summary.json", report)
    write_json(out / "example.json", example)
    (out / "section.md").write_text(section(report, tables), encoding="utf-8")
    checksums = [f"{sha(path)}  {path.name}" for path in sorted(out.iterdir())]
    (out / "sha256.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
