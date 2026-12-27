from argparse import ArgumentParser
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import adapter
from synthetic_test import record_synthetic


BASE = "8edb55807aa2eab9f58d904fee6d134ae29f5af6"
SCHEDULE = "research/hq_reviews/r59/kit/schedule.json"
PILOT = "research/hq_reviews/r25/pilot/nominal"
REAL_STATUS = {"source_revision": BASE, "annual_slots": {"used": 0, "total": 72, "authorization": "NOT_GRANTED"},
               "solver_invocations": 0, "market_paths": 0, "annual_outcomes": "UNKNOWN", "annual_risk": "UNKNOWN",
               "strict_transition_2020_03_02": "STOP", "S09-M2": "STOP",
               "actual_cash_available": "UNKNOWN", "market_execution": "UNKNOWN", "event_completeness": "UNKNOWN"}


class Failure(ValueError):
    def __init__(self, key, reason, status="STOP"):
        super().__init__(reason)
        self.report = adapter.refusal(key, reason, status)


def require(ok, key, reason):
    if not ok:
        raise Failure(key, reason)


def write_json(path, value):
    with path.open("x", encoding="utf-8", newline="\n") as out:
        json.dump(value, out, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
        out.write("\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_pins(repo):
    seen = set()
    for row in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        pin, name = row.split()
        require(name not in seen and not Path(name).is_absolute() and ".." not in Path(name).parts,
                "inputs.sha256", "Дубль или неверный путь в описи")
        try:
            actual = sha256((repo / name).read_bytes()).hexdigest()
        except FileNotFoundError as error:
            raise Failure(name, "Закрепленный вход отсутствует", "UNKNOWN") from error
        require(actual == pin, name, "Изменился SHA-256 входа")
        seen.add(name)
    require(len(seen) == 17, "inputs.sha256", "Неполная опись роли")


class GateData:
    def __init__(self, path):
        self.path = path
        self.calls = []

    def __getattr__(self, name):
        if name in ("inputs", "portfolio", "session"):
            self.calls.append(name)
            raise AssertionError("Годовой доступ закрыт")
        raise AttributeError(name)


def real_gates(repo, work):
    schedule = read_json(repo / SCHEDULE)
    require(len(schedule) == 72 and all(r["authorization"] == "NOT_GRANTED" for r in schedule),
            SCHEDULE, "Ожидаются 72 закрытых слота")
    results = {}
    for path in adapter.PATHS:
        slots = [r for r in schedule if r["path"] == path]
        data, executor_calls = GateData(path), []
        dest = work / (path + "_blocked")
        result = adapter.run_path(path, slots, data, executor_calls.append, dest)
        rows = list(adapter.components().journal.read_journal(dest / "journal.jsonl"))
        issue = f"{path}/H/2019-12-31/decision"
        require(result["status"] == "STOP" and result["issues"][0]["key"] == issue
                and len(rows) == 1 and rows[0]["kind"] == "stop" and not executor_calls and not data.calls,
                issue, "Запрет годового вызова не сработал")
        require(not (dest / "tasks").exists() and (dest / "tickets.jsonl").stat().st_size == 0
                and (dest / "receipts.jsonl").stat().st_size == 0, issue, "Возникла задача без допуска")
        results[path] = {"status": "STOP", "issues": result["issues"], "last_common": result["last_common"],
                         "known_initial_accounts": result["accounts"], "slots": len(slots),
                         "decision_calls": 0, "session_calls": len(data.calls), "execute_calls": len(executor_calls)}
    return results


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.reader(src)
        fields = next(reader)
        return fields, list(reader)


def rewrite(path, change, newline="\n"):
    header, rows = read_csv(path)
    change(header, rows)
    with path.open("w", encoding="utf-8", newline="") as out:
        save = csv.writer(out, lineterminator=newline)
        save.writerow(header)
        save.writerows(rows)


def pilot_checks(repo, scratch):
    pilot = repo / PILOT
    candidate = scratch / "pilot_copy"
    names = [f"{m}/{name}.csv" for m in adapter.MODELS for name in adapter.KEY_FIELDS]
    for relative in names:
        file = candidate / relative
        file.parent.mkdir(parents=True, exist_ok=True)
        copyfile(pilot / relative, file)
    baseline = adapter.compare_pilot(candidate, pilot)
    require(baseline["status"] == "OK" and baseline["matched_rows"] == 303
            and baseline["matched_daily_through"] == adapter.PILOT_END, "pilot/copy", "Копия эталона расходится")

    def decimal_quote(header, rows):
        i = header.index("fill_price_usd")
        exact = Fraction(rows[0][i]) * 100
        require(exact.denominator == 1, "pilot/price", "Нужны целые центы")
        rows[0][i] = f"{exact.numerator // 100}.{exact.numerator % 100:02d}"

    def increment_nav(header, rows):
        i = header.index("archive_nav_usd")
        rows[-1][i] = str(Fraction(rows[-1][i]) + Fraction(1, 100))

    def swap(header, rows):
        rows[:2] = rows[1], rows[0]

    def flip_sign(header, rows):
        i = header.index("archived_fill")
        rows[0][i] = str(-int(rows[0][i]))

    def drop_one(header, rows):
        del rows[2]

    h_fill, h_signals = "H/fills.csv", "H/signals.csv"
    rewrite(candidate / h_fill, decimal_quote)
    rewrite(candidate / h_signals, lambda header, rows: None, "\r\n")
    format_only = adapter.compare_pilot(candidate, pilot)
    require(format_only["status"] == "OK" and format_only["matched_rows"] == 303
            and format_only["representation"]["numeric_cells"] == 1 and format_only["representation"]["csv_rows"] > 0,
            "pilot/representation", "Представление числа ошибочно изменило сравнение")
    for relative in (h_fill, h_signals):
        copyfile(pilot / relative, candidate / relative)

    controls = {}
    for case, relative, change in (
        ("nav_cent", "M/daily.csv", increment_nav), ("order", "H/submitted.csv", swap),
        ("fill_sign", "B/fills.csv", flip_sign), ("missing_session", "M/daily.csv", drop_one),
    ):
        rewrite(candidate / relative, change)
        result = adapter.compare_pilot(candidate, pilot)
        boundary = result.get("first_difference")
        require(result["status"] == "STOP" and boundary and boundary["file"] == relative,
                "pilot/" + case, "Содержательная подмена не остановила сверку")
        controls[case] = result
        copyfile(pilot / relative, candidate / relative)
    (candidate / "M/daily.csv").unlink()
    missing = adapter.compare_pilot(candidate, pilot)
    require(missing["status"] == "UNKNOWN", "pilot/missing_file", "Отсутствие источника потеряло статус")
    return {"scope": "R25_PUBLISHED_PREFIX_CONTROL", "copy": baseline, "format_only": format_only,
            "substitutions": controls, "missing_file": missing}


def run(repo, out):
    out.mkdir(parents=True, exist_ok=False)
    code = 0
    try:
        check_pins(repo)
        with TemporaryDirectory() as temp:
            work = Path(temp).resolve()
            gates = real_gates(repo, work)
            write_json(out / "market_gate.json", gates)
            synthetic = record_synthetic(work)
            write_json(out / "synthetic_paths.json", {k: synthetic[k] for k in ("equal_passes", "comparison", "one_row")})
            write_json(out / "synthetic_stops.json", synthetic["stops"])
            write_json(out / "cash_example.json", synthetic["cash_example"])
            pilot = pilot_checks(repo, work)
            write_json(out / "pilot_control.json", pilot)
        report = {"status": "OK", "first_blockers": [r["issues"][0]["key"] for r in gates.values()],
                  "synthetic_windows": 12, "synthetic_sessions_per_book": 252, "synthetic_files_compared": 12,
                  "pilot_rows_compared": pilot["copy"]["matched_rows"], "pilot_through": adapter.PILOT_END}
    except (Failure, OSError, ValueError, KeyError, AssertionError) as error:
        report = error.report if isinstance(error, Failure) else adapter.refusal("r61/sol_2", str(error) or type(error).__name__)
        code = 2
    write_json(out / "status.json", {**REAL_STATUS, **report})
    hashes = [f"{sha256(f.read_bytes()).hexdigest()}  {f.name}\n" for f in sorted(out.iterdir())]
    (out / "output.sha256").write_text("".join(hashes), encoding="utf-8", newline="\n")
    return code


if __name__ == "__main__":
    args = ArgumentParser()
    args.add_argument("repo", type=Path)
    args.add_argument("out", type=Path)
    options = args.parse_args()
    raise SystemExit(run(options.repo.resolve(), options.out.resolve()))
