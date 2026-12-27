"""Проверка описи и счет мест без вызовов решений"""

import csv
import io
import json
from collections import defaultdict
from hashlib import sha256
from typing import NamedTuple

import adapter
from adapter import Refusal, require


HQ = "research/hq_reviews"
R74 = f"{HQ}/r74"
INVENTORY = f"{R74}/role.sha256"
PIN = "8f2be563cd8200b507f5f409ab7ad7cf0327f84b08fdafd606edb4047597c18e"
FILES = {
    "calendar": f"{R74}/m04/calendar.csv", "manifest": f"{R74}/m04/inputs.json",
    "windows": f"{HQ}/r71/layout/windows.csv", "sessions": f"{HQ}/r71/layout/sessions.csv",
}
MODELS = ("H", "B", "M")
MODES = (0, 1, 2)
COUNTS = {"prefix": 2, "year": 12}
FIRST, SHORT, LAST = "2019-12-31", "2020-02-03", "2020-12-30"


class Seat(NamedTuple):
    slot: int
    regime: int
    model: str
    stage: str
    window: int
    signal: str
    execution: str
    end: str
    through_signal: int
    through_end: int

    @property
    def path(self):
        return self.regime, self.model


def read_blob(root, relative):
    try:
        return (root / relative).read_bytes()
    except FileNotFoundError as error:
        raise Refusal("UNKNOWN", relative, "Нет закрепленного файла") from error


def read_csv(blob, key):
    reader = csv.DictReader(io.StringIO(blob.decode(), newline=""))
    require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), key, "Некорректный заголовок")
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), key, "Строка не соответствует заголовку")
    return rows


def load_inputs(root):
    manifest = read_blob(root, INVENTORY)
    require(sha256(manifest).hexdigest() == PIN, INVENTORY, "Изменился отпечаток описи")
    pins = {relative: digest for digest, relative in (line.split() for line in manifest.decode().splitlines())}
    contents, hashes = {}, {INVENTORY: PIN}
    for name, path in FILES.items():
        blob = read_blob(root, path)
        digest = sha256(blob).hexdigest()
        require(pins.get(path) == digest, path, "Файл расходится с закрепленным отпечатком")
        contents[name], hashes[path] = blob, digest
    meta = json.loads(contents.pop("manifest"))
    require(meta["project"] == "US_2020_M04_JOINT_01"
            and type(meta["budget_granted"]) is int and meta["budget_granted"] == 0,
            FILES["manifest"], "Различаются проект или нулевой допуск")
    require(hashes[FILES["calendar"]] == meta["calendar_sha256"], FILES["calendar"], "Отпечаток календаря расходится с манифестом")
    for name in ("windows", "sessions"):
        path = FILES[name]
        require(hashes[path] == meta["sha256"][path.removeprefix(HQ + "/")], path, "Календарные описи различаются")
    return {name: read_csv(blob, name) for name, blob in contents.items()}, hashes, meta


def check_count(size, target, key):
    require(size >= target, key, "Не хватает записей", "UNKNOWN")
    require(size == target, key, "Есть лишние записи")


def validate_calendar(table, windows, sessions):
    check_count(len(windows), 12, "windows")
    check_count(len(sessions), 252, "sessions")
    check_count(len(table), 126, "calendar")
    days = [row["date"] for row in sessions]
    require(FIRST < days[0] and days == sorted(set(days)) and days[-1] == LAST, "sessions", "Порядок или границы сессий различаются")
    require(days[20:22] == ["2020-01-31", SHORT], "sessions/prefix", "Изменилась граница префикса")
    indexed = {day: i for i, day in enumerate((FIRST, *days))}
    grouped = defaultdict(list)
    for row in sessions:
        grouped[row["signal"]].append(row["date"])
    owned, previous = [], FIRST
    for window in windows:
        signal = window["signal"]
        keys = grouped.get(signal, [])
        require(keys and previous == signal < keys[0] == window["execution"] and keys[-1] == window["end"]
                and len(keys) == int(window["sessions"]), f"windows/{signal}", "Даты или стык окна различаются")
        owned.extend(keys)
        previous = keys[-1]
    require(owned == days and previous == LAST, "windows", "Окна не покрывают сессии однократно")

    coordinates = [(regime, stage, model, number, window) for regime in MODES
                   for stage, count in COUNTS.items() for model in MODELS
                   for number, window in enumerate(windows[:count], 1)]
    result = []
    for i, (row, coordinate) in enumerate(zip(table, coordinates, strict=True), 1):
        regime, stage, model, window_no, window = coordinate
        signal, execution = window["signal"], window["execution"]
        end = SHORT if stage == "prefix" and window_no == 2 else window["end"]
        done, limit = indexed[signal], indexed[end]
        expected = {"slot": str(i), "regime": str(regime), "stage": stage, "model": model, "window": str(window_no),
                    "signal": signal, "execution": execution, "end": end, "transitions": str(limit - done),
                    "authorization": "NOT_GRANTED"}
        require(row == expected, f"calendar/{i}", "Изменились порядок, границы или допуск места")
        result.append(Seat(i, regime, model, stage, window_no, signal, execution, end, done, limit))
    return tuple(result)


def continuation(stage, outcome, completed):
    result = adapter.process({"op": "continuation", "stage": stage, "outcome": outcome, "completed": completed})
    if result["status"] != "OK":
        raise Refusal(result["status"], result["key"], result["reason"])
    return result


def stop_counts(seats):
    rows = []
    for index, seat in enumerate(seats):
        check = continuation(seat.stage, "DEPENDENT_UNKNOWN", seat.through_signal)
        remaining = seats[index + 1:]
        blocked = [later for later in remaining if later.path == seat.path]
        year_skipped = sum(later.stage == "year" for later in blocked) if check["skip_year"] else 0
        require(year_skipped == (12 if seat.stage == "prefix" else 0), f"calendar/{seat.slot}", "Префикс должен исключить свой год")
        rows.append({
            "slot": seat.slot, "regime": seat.regime, "stage": seat.stage, "model": seat.model,
            "window": seat.window, "signal": seat.signal, "first_close": seat.execution, "end": seat.end,
            "completed_min": seat.through_signal, "completed_max": seat.through_end,
            "local_remaining_independent": len(remaining) - len(blocked),
            "local_remaining_dependent": len(blocked), "local_skip_paired_year": int(check["skip_year"]),
            "local_year_slots_skipped": year_skipped, "local_terminal_result": "UNKNOWN",
            "global_remaining_forbidden": len(remaining), "global_forbidden_if_current_unissued": len(remaining) + 1,
            "authorization": "NOT_GRANTED",
        })
    return rows


def stage_bounds(rows):
    result = []
    for stage, total in adapter.TOTAL.items():
        selected = [row for row in rows if row["stage"] == stage]
        row = {"stage": stage, "slots": len(selected), "terminal_transitions": total,
               "first_date": min(r["signal"] for r in selected), "last_date": max(r["end"] for r in selected),
               "completed_min": min(r["completed_min"] for r in selected), "completed_max": max(r["completed_max"] for r in selected)}
        for field in ("local_remaining_independent", "local_remaining_dependent", "global_remaining_forbidden"):
            row[f"{field}_min"], row[f"{field}_max"] = min(r[field] for r in selected), max(r[field] for r in selected)
        result.append(row)
    return result
