"""Проверить ключи сигналов R71 и получить вымышленные примеры"""

import argparse
import csv
import hashlib
import json
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from adapter import positive_scale, security_id, signal_date
from chapter import section
from examples import lot_cases, signal_cases


ROOT_PATH = Path("research/hq_reviews/r71")
BASE = "bd144384d1506ffce6287478e3f6e1db682e765a"
START, END = "2019-12-31", "2020-12-30"
MASSES = (Fraction(1, 9), Fraction(4, 9), Fraction(4, 9))
LAYOUT_COUNTS = {"windows": 12, "sessions": 252, "universe": 490, "marks": 490}
SCALE_COLUMNS = ("regime", "mass", "t", "date", "scale", "signal", "next_close")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def verify_inputs(root: Path) -> dict[str, str]:
    checked = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, key = line.split(maxsplit=1)
        path = root / key
        require(path.is_file(), key, "закрепленный файл отсутствует", "UNKNOWN")
        observed = hashlib.sha256(path.read_bytes()).hexdigest()
        require(expected == observed, key, "SHA-256 отличается от закрепленной версии")
        checked[key] = observed
    return checked


def read_csv(root, relative, count, columns=None):
    with (root / relative).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if columns is not None:
            require(set(columns) <= set(reader.fieldnames or ()), str(relative), "нет столбца шкалы", "UNKNOWN")
            rows = [{field: row[field] for field in columns} for row in reader]
        else:
            rows = list(reader)
    require(len(rows) == count, str(relative), "число строк отличается от описи", "UNKNOWN")
    return rows


def keyed(rows, columns, label):
    result = {}
    for row in rows:
        key = tuple(row.get(field) for field in columns)
        require(all(key) and key not in result, label, f"пустой или повторный ключ {key}")
        result[key] = row
    return result


def natural(value, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal(), key, "ожидается неотрицательное целое")
    return int(value)


def scale_value(value, key):
    try:
        return positive_scale(value)
    except ValueError as error:
        raise Issue("STOP", key, str(error)) from None


def calendar(windows, sessions):
    by_signal = keyed(windows, ("signal",), "windows")
    scheduled = defaultdict(list)
    for (signal, today), _ in keyed(sessions, ("signal", "date"), "sessions").items():
        require((signal,) in by_signal and signal_date(today), f"sessions/{signal}/{today}", "неверный ключ сессии")
        scheduled[signal].append(today)
    dates = [START]
    ordered = []
    for (signal,), row in sorted(by_signal.items()):
        days = sorted(scheduled[signal])
        key = f"windows/{signal}"
        require(days and len(days) == natural(row["sessions"], key), key, "нет полного календаря окна", "UNKNOWN")
        require(signal == dates[-1] and signal < days[0] and (days[0], days[-1]) == (row["execution"], row["end"]),
                key, "не согласуются стык, следующее закрытие или конец окна")
        dates.extend(days)
        ordered.append(row)
    require(len(ordered) == 12 and len(dates) == len(set(dates)) == 253 and dates[-1] == END,
            "sessions", "нет единого календаря на 253 даты", "UNKNOWN")
    return dates, ordered


def scale_grid(rows, dates, windows):
    signals = {row["signal"] for row in windows}
    executions = {row["execution"] for row in windows}
    index = {}
    for row in rows:
        regime = natural(row["regime"], "scale/regime")
        t = natural(row["t"], "scale/t")
        key = f"scale/{regime}/{t}"
        require(0 <= regime < len(MASSES) and t < len(dates) and (regime, t) not in index, key, "неверный или повторный ключ")
        today = dates[t]
        require(row["date"] == today and row["signal"] == str(int(today in signals))
                and row["next_close"] == str(int(today in executions)), key, "дата или флаги шкалы расходятся с календарем")
        value = scale_value(row["scale"], key)
        require(scale_value(row["mass"], key) == MASSES[regime] and (t != 0 or value == 1), key, "неверная масса или начальная шкала")
        index[regime, t] = value
    require(len(index) == len(MASSES) * len(dates), "scale", "неполная шкала", "UNKNOWN")
    return index


def signal_layout(layout, scale_rows):
    dates, windows = calendar(layout["windows"], layout["sessions"])
    numbers = {today: t for t, today in enumerate(dates)}
    scale = scale_grid(scale_rows, dates, windows)
    union = keyed(layout["universe"], ("signal", "security_id"), "universe")
    marks = keyed(layout["marks"], ("signal", "security_id"), "marks")
    require(union.keys() == marks.keys(), "marks", "ключи отметок расходятся с universe", "UNKNOWN")
    known_by_signal = defaultdict(dict)
    for (signal, sid), row in union.items():
        key = f"universe/{signal}/{sid}"
        require(security_id(sid) and signal in numbers and row["active"] in ("0", "1"), key, "неверный ключ или флаг")
        mark = marks[signal, sid]
        require((row["active"], row["ordinal"]) == (mark["active"], mark["ordinal"]), key, "отметка расходится с порядком состава")
        require(mark["nominal_mark_admitted"] in ("0", "1") and mark["strict_status"] in ("OK", "UNKNOWN", "STOP"),
                key, "неверный статус отметки")
        known_by_signal[signal][sid] = row
    require(set(known_by_signal) == {row["signal"] for row in windows}, "universe", "нет однозначного набора сигналов", "UNKNOWN")

    previous, seen = set(), set()
    passports, restrictions = [], []
    first_entries = reentries = departures = active_keys = exit_keys = 0
    for window in windows:
        signal = window["signal"]
        rows = known_by_signal[signal]
        ranks = sorted((natural(row["ordinal"], f"universe/{signal}/{sid}"), sid) for sid, row in rows.items()
                       if row["active"] == "1")
        require([rank for rank, _ in ranks] == list(range(1, 17)) and natural(window["active"], signal) == 16,
                f"universe/{signal}", "активный порядок не задан однозначно")
        active = [sid for _, sid in ranks]
        active_set = set(active)
        known = set(rows)
        require(known == seen | active_set and len(known) == natural(window["known"], signal)
                and all(row["ordinal"] == "" for sid, row in rows.items() if sid not in active_set),
                f"universe/{signal}", "список известных ключей расходится с составом до сигнала")
        require(all(marks[signal, sid]["next_session"] == window["execution"] for sid in known),
                f"marks/{signal}", "следующая сессия отметки расходится с календарем")
        enters = [sid for sid in active if sid not in seen]
        returns = [sid for sid in active if sid in seen and sid not in previous]
        removed = sorted(previous - active_set)
        potential = sorted(known - active_set)
        active_missing = [sid for sid in active if marks[signal, sid]["nominal_mark_admitted"] == "0"]
        exit_missing = [sid for sid in potential if marks[signal, sid]["nominal_mark_admitted"] == "0"]
        strict_active = sum(marks[signal, sid]["strict_status"] != "OK" for sid in active)
        strict_exit = sum(marks[signal, sid]["strict_status"] != "OK" for sid in potential)
        first_entries += len(enters)
        reentries += len(returns)
        departures += len(removed)
        active_keys += len(active)
        exit_keys += len(potential)
        for regime, mass in enumerate(MASSES):
            passports.append(dict(
                regime=regime, mass=mass, signal=signal, t=numbers[signal], scale=scale[regime, numbers[signal]],
                next_close_key=window["execution"], end=window["end"],
                active_count=len(active), active_ids_in_matrix_order=" ".join(active), known_mark_keys=len(known),
                new_count=len(enters), new_ids=" ".join(enters), reentry_count=len(returns), reentry_ids=" ".join(returns),
                newly_inactive_ids=" ".join(removed), possible_exits_count=len(potential),
                possible_exit_ids_if_held=" ".join(potential), nominal_active_mark_keys=len(active) - len(active_missing),
            ))
        restrictions.append(dict(
            signal=signal, regimes="0 1 2", positions_status="UNKNOWN", actual_exit_status="UNKNOWN", market_path_status="STOP",
            strict_active_unavailable_count=strict_active, strict_possible_exit_unavailable_count=strict_exit,
            missing_nominal_active_ids=" ".join(active_missing), missing_nominal_exit_ids_if_held=" ".join(exit_missing),
            missing_nominal_exit_mark_reasons=" ".join(marks[signal, sid]["mark_status"] for sid in exit_missing),
            missing_nominal_exit_status="UNKNOWN_IF_HELD" if exit_missing else "NO_KEY_GAP",
            exit_rule="HELD_MINUS_ACTIVE",
        ))
        previous, seen = active_set, known
    counts = dict(
        signals=len(windows), dates=len(dates), transitions=len(dates)-1, passport_rows=len(passports),
        active_keys=active_keys, mark_keys=len(marks), first_entries=first_entries, reentries=reentries,
        departures=departures, possible_exit_keys=exit_keys,
    )
    return passports, restrictions, counts


def calculate(root: Path):
    receipt: dict[str, Any] = dict(
        base_revision=BASE, role="sol_1", scope="US_M04_SIGNAL_PREPARATION",
        market_path_status="STOP", annual_risk_status="UNKNOWN", scenario_security_price_application="NOT_GRANTED",
    )
    try:
        checked = verify_inputs(root)
        receipt["inputs_sha256"] = checked
        meta_path = ROOT_PATH / "factors/summary.json"
        meta = json.loads((root / meta_path).read_text(encoding="utf-8"))
        scale_path = ROOT_PATH / "factors/scale.csv"
        require(meta["scale_sha256"] == checked[str(scale_path)] and meta["account_runs"] == 0
                and meta["security_price_application"] == "NOT_GRANTED", str(meta_path), "не согласуется опись шкалы")
        sources = json.loads((root / ROOT_PATH / "layout/sources.json").read_text(encoding="utf-8"))
        layout = {}
        for name, count in LAYOUT_COUNTS.items():
            path = ROOT_PATH / "layout" / f"{name}.csv"
            require(sources[name]["output"] == checked[str(path)], str(path), "не совпадает хеш в описи ключей")
            layout[name] = read_csv(root, path, count)
        scales = read_csv(root, scale_path, 759, SCALE_COLUMNS)
        signals, restrictions, counts = signal_layout(layout, scales)
    except Issue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}, {}
    receipt.update(status="OK", issues=[], factor_source_revision=meta["base"], factor_grant_revision=meta["grant"],
                   layout_sources={name: sources[name]["sha256"] for name in LAYOUT_COUNTS}, **counts)
    cases = signal_cases()
    return (receipt, dict(signals=signals, restrictions=restrictions, lots=lot_cases()),
            dict(example=cases["exit_refused"], synthetic=dict(scope="SYNTHETIC_ONLY", cases=cases)))


def scalar(value):
    return str(value) if isinstance(value, Fraction) else value


def write(destination: Path, receipt, tables, examples):
    destination.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    for name, obj in dict(receipt=receipt, **examples).items():
        (destination / f"{name}.json").write_text(
            json.dumps(obj, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    (destination / "section.md").write_text(section(receipt, tables, examples), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, tables, examples = calculate(args.root)
    write(args.destination, receipt, tables, examples)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
