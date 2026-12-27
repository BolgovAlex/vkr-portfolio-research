import csv
import json
import sys
from collections import defaultdict
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import report


BASE = "918ff1488794dd33da5899abb066a48a476706de"
HERE = Path(__file__).resolve().parent
R66 = Path("research/hq_reviews/r66")
FORECAST = Path("research/hq_reviews/r25/results/astra")
SCOPE = "US_DEVELOPMENT_CONDITIONAL_FIXED_BASKET"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_inputs(root):
    pinned = {}
    for line in (HERE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        try:
            actual = digest(root / file)
        except FileNotFoundError:
            return pinned, {"key": file, "reason": "Отсутствует закрепленный вход"}
        if actual != expected:
            return pinned, {"key": file, "reason": "Не совпадает SHA-256"}
        pinned[file] = actual
    return pinned, None


def validate_intervals(path, latest):
    rows = adapter.indexed(path, ("signal", "scenario"), ("origin", "entry", "exit", "weight", "ordered", "complete", "status"))
    groups = defaultdict(list)
    for (signal, scenario), row in rows.items():
        key = f"intervals.csv/{signal}/{scenario}"
        origin, entry, exit_date = (adapter.iso(row[name], f"{key}/{name}") for name in ("origin", "entry", "exit"))
        adapter.require(origin < entry < exit_date < signal and row["weight"] == "1/60" and
                        row["ordered"] == row["complete"] == "1" and row["status"] == "PASS",
                        key, "Недопустимый обучающий интервал или вес")
        groups[signal].append((adapter.integer(scenario, key), entry, exit_date))
    differ = latest.keys() ^ groups.keys()
    adapter.require(not differ, f"intervals.csv/{min(differ, default='signal')}", "Сигналы не совпали с прогнозами")
    for signal, entries in groups.items():
        entries.sort()
        adapter.require([n for n, _, _ in entries] == list(range(1, adapter.SCENARIOS + 1)),
                        f"intervals.csv/{signal}", "Нет 60 последовательных обучающих интервалов")
        adapter.require(entries[-1][2] == latest[signal] and all(x[2] == y[1] for x, y in zip(entries, entries[1:])),
                        f"intervals.csv/{signal}", "Выходы обучения расходятся с рядами или прогнозом")
    return len(rows)


def formatted(data):
    if isinstance(data, Fraction):
        return format(data, ".15f")
    if isinstance(data, dict):
        return {k: formatted(v) for k, v in data.items()}
    if isinstance(data, list):
        return [formatted(v) for v in data]
    return data


def write_json(path, data):
    path.write_text(json.dumps(formatted(data), indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n", restval=adapter.UNKNOWN)
        writer.writeheader()
        writer.writerows(formatted(rows))


def verify_coverage(data):
    rows = data["rows"]
    stats = {kind: sum(row["status"] == kind for row in rows) for kind in ("CONDITIONAL", "UNKNOWN", "INCOMPLETE")}
    adapter.require(stats == {"CONDITIONAL": 9, "UNKNOWN": 2, "INCOMPLETE": 1}
                    and sum(r["observed"] for r in rows) == 174 and rows[-1]["signal"] == "2020-11-30"
                    and len(data["scenarios"]) == 11 * adapter.SCENARIOS and len(data["bounds"]) == 8,
                    "coverage", "Покрытие не совпало с закрепленной панелью")
    return stats


def run(root, out):
    pinned, failure = verify_inputs(root)
    out.mkdir(parents=True, exist_ok=False)
    status = {
        "base_sha": BASE, "scope": SCOPE, "annual_attempt": "STOP", "annual_risk": "UNKNOWN",
        "forecast_release_at_utc": "UNKNOWN", "market_runs": 0, "numerical_searches": 0,
        "inputs_sha256": pinned, "status": "STOP",
    }
    if failure:
        status["issues"] = [failure]
    else:
        data = adapter.analyze(root / R66 / "observations", root / FORECAST / "forecasts.csv", root / FORECAST / "matrices")
        write_csv(out / "basket.csv", data["rows"])
        write_csv(out / "scenario_baskets.csv", data["scenarios"])
        write_csv(out / "bounds_witnesses.csv", data["bounds"])
        write_json(out / "observations_status.json", data["details"])
        if data["status"] != "OK":
            status["issues"] = data["issues"]
        else:
            try:
                status["training_intervals_checked"] = validate_intervals(root / FORECAST / "intervals.csv",
                                                                           data["last_train_exit"])
                status["basket_rows"] = verify_coverage(data)
                stats = report.summarize(data["rows"], data["bounds"])
                write_csv(out / "leave_one_signal_out.csv", stats["omitted"])
                write_csv(out / "mean_vs_crps_examples.csv", stats["examples"])
                write_json(out / "summary.json", {k: v for k, v in stats.items() if k not in ("examples", "omitted")})
                (out / "section.md").write_text(report.chapter(data["rows"], stats, data["bounds"]), encoding="utf-8")
                (out / "figure.svg").write_text(report.figure(data["rows"]), encoding="utf-8")
                status.update(status="OK", joint_matrices=len(data["scenarios"]) * 2 // adapter.SCENARIOS,
                              known_security_outcomes=174, missing_closed_outcomes=2, incomplete_horizon_outcomes=16)
            except adapter.EvidenceError as error:
                status["issues"] = [error.issue]
    write_json(out / "status.json", status)
    pins = "".join(f"{digest(path)}  {path.name}\n" for path in sorted(out.iterdir()))
    (out / "output.sha256").write_text(pins, encoding="utf-8")
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT_DIRECTORY")
    state = run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
    print(state["status"], SCOPE)
    raise SystemExit(0 if state["status"] == "OK" else 1)
