from argparse import ArgumentParser
import csv
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import Blocked, START, need, process
from controls import R25, R57, R58, control_checks, example_request, march_controls
from planning import index_settlements, liquidity_summary, liquidity_table, plan_table


BASE = "a244ab27e77a31bbaf8646dca5916e8eb1e9ed59"
SETTLEMENTS = f"{R25}/results/terra_b/final/settlements.csv"
SLOTS = "research/hq_reviews/r29/inputs/slots.csv"
PINS = (
    f"{R58}/common.py", f"{R58}/inputs/manifest.csv", f"{R58}/inputs/annual/windows.csv",
    *(f"{R58}/inputs/annual/{b}.json" for b in "HBM"),
    *(f"{R25}/inputs/{name}.csv" for name in ("sessions", "universe", "windows")),
    SETTLEMENTS, SLOTS, f"{R25}/results/terra_b/final/events.csv",
    *(f"{R57}/inputs/{name}.csv" for name in ("positions", "rights")),
    *(f"{R25}/pilot/nominal/{b}/{kind}.csv" for b in "HBM"
      for kind in ("daily", "submitted", "fills")),
)


def check_pins(root):
    offered = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        digest, path = line.split()
        need(path not in offered, path, "Дубль хеша входа")
        offered[path] = digest
    need(offered.keys() == set(PINS), "inputs.sha256", "Изменился список разрешенных входов")
    for path in PINS:
        try:
            actual = sha256((root / path).read_bytes()).hexdigest()
        except OSError as error:
            raise Blocked("UNKNOWN", path, "Не найден закрепленный вход") from error
        need(actual == offered[path], path, "Хеш исходного файла изменился")


def shared_calendar(root):
    spec = spec_from_file_location("r58_hq_calendar", root / R58 / "common.py")
    common = module_from_spec(spec)
    spec.loader.exec_module(common)
    common.pins("calendar")
    return common, common.calendar()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def prepare(root):
    check_pins(root)
    common, grid = shared_calendar(root)
    windows = common.read(root / R58 / "inputs/annual/windows.csv")
    need(list(grid) == [r["signal"] for r in windows], "annual/windows.csv", "Сигналы расходятся с календарем")
    for row in windows:
        dates, ids = grid[row["signal"]]
        need(row["execution"] == dates[0] and row["end"] == dates[-1]
             and int(row["sessions"]) == len(dates) and int(row["known"]) == len(ids),
             row["signal"], "Окно штаба и календарь расходятся")
    session_days = [day for dates, _ in grid.values() for day in dates]
    settlement = index_settlements(session_days, common.read(root / SETTLEMENTS))
    liquidity = liquidity_table(grid, session_days, settlement)
    sessions = plan_table(grid, session_days, common.read(root / SLOTS), liquidity)
    tables = {
        "calendar.csv": sessions, "liquidity.csv": liquidity,
        "short_controls.csv": control_checks(root, common.read, session_days, settlement),
        "march_snapshots.csv": march_controls(root, read_json, session_days),
    }
    request = example_request()
    response = process(request)
    need(response["status"] == "OK" and response["account"]["nav_micro"] == 1_605_962_000,
         "SYNTHETIC_ONLY", "Расчет искусственного дня не сошелся")
    first = [
        {"pass": row["pass"], "model": row["model"], "slot": row["slot"], "signal": START,
         "key": f"{row['pass']}/{row['model']}/{START}/decision", "status": "NOT_GRANTED",
         "reason": "Годовое решение на собственном счете требует отдельного допуска"}
        for row in sessions if row["window_signal"] == START and row["previous_close"] == START
    ]
    documents = {
        "example.json": {"request": request, "response": response},
        "liquidity_summary.json": liquidity_summary(liquidity),
    }
    return tables, documents, first


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8", newline="\n")


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_status(out, **result):
    write_json(out / "status.json", {
        "source_revision": BASE, "experiment": "US_2020_R58",
        "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
        "annual_slots": {"used": 0, "total": 72, "authorization": "NOT_GRANTED"},
        "annual_account_outcomes": "UNKNOWN", "annual_adaptive_risk": "UNKNOWN",
        "market_execution": "UNKNOWN", "event_completeness": "UNKNOWN",
        "actual_credit": "UNKNOWN", "actual_cash_available": "UNKNOWN", **result,
    })
    manifest = "".join(f"{sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                       for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(manifest, encoding="utf-8", newline="\n")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        tables, documents, first = prepare(root)
    except Blocked as error:
        write_status(out, calculation=error.status, dependent="STOP", issues=[error.issue])
        return 2
    except (OSError, KeyError, ValueError, ArithmeticError, csv.Error) as error:
        write_status(out, calculation="UNKNOWN", dependent="STOP",
                     issues=[{"key": "handoff", "reason": str(error)}])
        return 2
    for name, rows in tables.items():
        write_csv(out / name, rows)
    for name, value in documents.items():
        write_json(out / name, value)
    write_status(out, calculation="PASS", calendar_sessions_per_book=252, original_signals=12,
                 calendar_rows=len(tables["calendar.csv"]), short_control_transitions=len(tables["short_controls.csv"]),
                 march_control_snapshots=len(tables["march_snapshots.csv"]), first_blockers=first)
    return 0


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    raise SystemExit(run(args.repo.resolve(), args.out.resolve()))
