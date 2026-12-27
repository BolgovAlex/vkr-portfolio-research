from argparse import ArgumentParser
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import Fault, analyze, load_calendar, require
from synthetic import exercise
from thesis import chapter, figure


BASE = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
FIXED = "research/hq_reviews/r62/fixed"
END = "2020-03-31"
PINS = {*(f"{FIXED}/{name}.csv" for name in ("daily", "positions", "orders")),
        "research/hq_reviews/r25/inputs/sessions.csv", "research/hq_reviews/r25/inputs/windows.csv"}
REAL_STATUS = {"source_revision": BASE, "scope": "US_2020_CONDITIONAL_QUARTER",
               "annual_slots": {"used": 0, "total": 72, "authorization": "NOT_GRANTED"},
               "actual_cash_available": "UNKNOWN", "market_execution": "UNKNOWN",
               "annual_adaptive_risk": "UNKNOWN", "annual_outcomes": "UNKNOWN",
               "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
               "optimizer_invocations": 0, "new_market_paths": 0}


def check_pins(repo):
    seen = set()
    for row in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        pin, name = row.split()
        require(name in PINS and name not in seen, "inputs.sha256", "Не совпадает опись входов роли")
        try:
            actual = sha256((repo / name).read_bytes()).hexdigest()
        except FileNotFoundError as error:
            raise Fault(name, "Закрепленный вход отсутствует", "UNKNOWN") from error
        require(actual == pin, name, "Изменился SHA-256 входа")
        seen.add(name)
    require(seen == PINS, "inputs.sha256", "Неполная опись входов роли")


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        out.write("\n")


def write_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, out):
    out.mkdir(parents=True, exist_ok=False)
    code = 0
    try:
        check_pins(repo)
        observed = analyze(repo / FIXED, END)
        require(observed["status"] == "OK", "fixed", str(observed["issues"]), observed["status"])
        dates, windows = load_calendar()
        valuations = len(observed["rows"]["daily"])
        orders = sum(row["submitted"] for row in observed["rows"]["daily"])
        filled = sum(row["filled"] for row in observed["rows"]["daily"])
        require(valuations == 189 and orders == 105 and len(observed["rows"]["windows"]) == 9,
                "fixed", "Не совпадают размер панели, число подач или число окон")
        with TemporaryDirectory() as temp:
            tests = exercise(Path(temp))
        for name, rows in observed["rows"].items():
            if rows:
                write_csv(out / (name + ".csv"), rows)
        write_json(out / "summary.json", observed["summary"])
        write_json(out / "synthetic.json", tests)
        (out / "section.md").write_text(chapter(observed), encoding="utf-8", newline="\n")
        (out / "figure.svg").write_text(figure(observed), encoding="utf-8", newline="\n")
        report = {"status": "OK", "end": observed["end"], "issues": [], "valuations": valuations,
                  "submitted": orders, "filled": filled, "observed_sessions_per_book": observed["summary"]["sessions_per_book"],
                  "calendar_sessions": len(dates) - 1, "calendar_windows": len(windows)}
    except (Fault, OSError, ValueError, AssertionError, KeyError) as error:
        status = error.status if isinstance(error, Fault) else "STOP"
        issue = error.issue if isinstance(error, Fault) else {"key": "r62/sol_2", "reason": str(error) or type(error).__name__}
        report = {"status": status, "issues": [issue]}
        code = 2
    write_json(out / "status.json", {**REAL_STATUS, **report})
    hashes = [f"{sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out / "output.sha256").write_text("".join(hashes), encoding="utf-8", newline="\n")
    return code


if __name__ == "__main__":
    args = ArgumentParser()
    args.add_argument("repo", type=Path)
    args.add_argument("out", type=Path)
    requested = args.parse_args()
    raise SystemExit(run(requested.repo.resolve(), requested.out.resolve()))
