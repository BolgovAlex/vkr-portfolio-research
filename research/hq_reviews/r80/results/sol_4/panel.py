"""Проверяет опись tape и выбирает пары сигнал и первое закрытие"""

import csv
import io
from collections import defaultdict
from hashlib import sha256


BASE_SHA = "dd6d911ecf85171c9ecf8a95aac421a0e8282c8b"
CYCLE = "research/hq_reviews/r80"
MANIFEST = f"{CYCLE}/tape.sha256"
MANIFEST_SHA = "385b5eb74a8226f8ec5f9914ea552e8e4da88e139f1688597e9c3f4076b2b6ee"
PANEL = f"{CYCLE}/panel"
PANEL_MANIFEST = f"{PANEL}/files.sha256"
CALENDAR, MARKS, EVENTS = (f"{PANEL}/{name}.csv" for name in ("calendar", "marks", "events"))
YEARS = ("2019", "2020", "2021")
CLOSES = {y: f"{PANEL}/closes_{y}.csv" for y in YEARS}
PANEL_FILES = (CALENDAR, MARKS, EVENTS, *CLOSES.values())
ACTIVE = "research/hq_reviews/r79/shared/active.csv"
SIGNALS = "research/hq_reviews/r79/decision_dates.csv"
INPUTS = (ACTIVE, SIGNALS, *PANEL_FILES, PANEL_MANIFEST, f"{CYCLE}/tape-paths.txt", f"{CYCLE}/CONTRACT.md",
          f"{CYCLE}/HQ_REVIEW_R80.md", f"{CYCLE}/TRANSFER_PROTOCOL.md", f"{CYCLE}/TRANSFER_ADMISSION.md")
WINDOW = ("year", "signal")
SIGNAL_KEY = (*WINDOW, "security_id")
DAY = ("year", "date")
DAY_KEY = (*WINDOW, "date", "security_id")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def as_key(row, fields):
    return tuple(row[name] for name in fields)


def index(records, fields, label):
    result = {}
    for row in records:
        key = as_key(row, fields)
        require(key not in result, f"Повтор ключа {key} в {label}")
        result[key] = row
    return result


def require_keys(found, expected, label):
    if found != expected:
        missing = min(expected - found, default=None)
        extra = min(found - expected, default=None)
        raise ValueError(f"Ключи {label} расходятся: нет {missing}, лишний {extra}")


def checksums(raw):
    checks = {}
    for line in raw.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        require(name not in checks, f"Повтор пути в описи {name}")
        checks[name] = digest
    return checks


def read_inputs(repo):
    require((repo / MANIFEST).is_file(), f"Нет закрепленного входа {MANIFEST}")
    manifest = (repo / MANIFEST).read_bytes()
    require(sha256(manifest).hexdigest() == MANIFEST_SHA, "Изменилась опись tape R80")
    checks = checksums(manifest)
    data = {}
    for name in INPUTS:
        path = repo / name
        require(path.is_file(), f"Нет закрепленного входа {name}")
        raw = path.read_bytes()
        require(sha256(raw).hexdigest() == checks.get(name), f"Неверная версия {name}")
        data[name] = raw
    inner = checksums(data[PANEL_MANIFEST])
    require(set(inner) == set(PANEL_FILES) and all(inner[name] == checks[name] for name in inner), "Описи панели и tape расходятся")
    return data, {MANIFEST: MANIFEST_SHA, **{name: checks[name] for name in INPUTS}}


def price(row, key):
    status, reason = row["status"], row["reason"]
    intervals = int(row["rows"])
    if status == "CONDITIONAL":
        cents = int(row["cents"])
        require(cents > 0 and intervals == 1 and reason == "OK", f"Недопустимая условная цена {key}")
        return cents
    require(status == "UNKNOWN" and not row["cents"] and (reason == "ABSENT" and intervals == 0 or
            reason == "BASIS" and intervals > 0), f"Противоречивый статус цены {key}")
    return None


def build_windows(calendar_rows, signals, active_rows):
    calendar = index(calendar_rows, DAY, "calendar.csv")
    decisions = index(signals, WINDOW, "decision_dates.csv")
    raw_active = index(active_rows, SIGNAL_KEY, "active.csv")
    signal_set = set()
    trading = defaultdict(list)
    for (year, day), row in sorted(calendar.items()):
        require(year in YEARS and all(row[name] in ("0", "1") for name in ("trading", "settlement", "signal")),
                f"Неверная календарная строка {year}/{day}")
        if row["trading"] == "1":
            trading[year].append(day)
        if row["signal"] == "1":
            require(row["trading"] == "1", f"Сигнал вне торговой сессии {year}/{day}")
            signal_set.add((year, day))
    require_keys(signal_set, set(decisions), "сигналы календаря")
    active = defaultdict(dict)
    for (year, signal, issue), row in raw_active.items():
        require((year, signal) in decisions and bool(issue) and row["replaced"] in ("0", "1"),
                f"Неверный ключ состава {year}/{signal}/{issue}")
        active[year, signal][issue] = row["ordinal"]
    require_keys(set(active), set(decisions), "состав на сигнале")

    windows = {}
    for year in YEARS:
        year_signals = sorted(signal for y, signal in decisions if y == year)
        days = trading[year]
        start = f"{int(year)-1}-12-31"
        require(len(year_signals) == 12 and len(days) == 253 and days[0] == start == year_signals[0],
                f"Ожидался отдельный старт с двенадцатью сигналами и 252 переходами {year}")
        seen = set()
        for i, signal in enumerate(year_signals):
            upper = year_signals[i + 1] if i + 1 < len(year_signals) else days[-1]
            current = active[year, signal]
            require(sorted(int(ordinal) for ordinal in current.values()) == list(range(1, 17)), f"Неверные ординалы {year}/{signal}")
            seen.update(current)
            window_days = [day for day in days if signal < day <= upper]
            require(bool(window_days), f"Нет следующего закрытия {year}/{signal}")
            windows[year, signal] = {"issues": {issue: current.get(issue, "") for issue in sorted(seen)},
                                     "days": window_days, "execution": window_days[0]}
    return calendar, windows


def first_rows(marks, closes, events, windows):
    mark_map = index(marks, SIGNAL_KEY, "marks.csv")
    close_map = index(closes, DAY_KEY, "closes")
    event_map = index(events, (*DAY_KEY, "kind"), "events.csv")
    expected_marks = {(*window, issue) for window, case in windows.items() for issue in case["issues"]}
    expected_closes = {(*window, day, issue) for window, case in windows.items() for day in case["days"] for issue in case["issues"]}
    require_keys(set(mark_map), expected_marks, "сигнальные цены")
    require_keys(set(close_map), expected_closes, "дневные цены")
    by_day = defaultdict(list)
    for key, row in event_map.items():
        require(key[:4] in close_map and row["trading"] == "1" and row["status"] in ("CONDITIONAL", "STOP") and
                int(row["rows"]) > 0, f"Строка события вне совместимой сессии {key}")
        by_day[key[:4]].append(row)
    for key, row in close_map.items():
        case = windows[key[:2]]
        require(row["ordinal"] == case["issues"][key[3]] and int(row["event_rows"]) == len(by_day.get(key, ())),
                f"Состав или счетчик событий расходится {key}")
        price(row, key)

    result = []
    for (year, signal), case in windows.items():
        day = case["execution"]
        for issue, ordinal in case["issues"].items():
            mark_key = (year, signal, issue)
            close_key = (year, signal, day, issue)
            mark_row, close_row = mark_map[mark_key], close_map[close_key]
            require(mark_row["ordinal"] == ordinal, f"Состав на сигнале расходится {mark_key}")
            events_here = by_day.get(close_key, [])
            stop_kinds = sorted({row["kind"] for row in events_here if row["status"] == "STOP"})
            result.append({"year": year, "signal": signal, "date": day, "security_id": issue,
                           "cohort": "active" if ordinal else "former", "ordinal": int(ordinal) if ordinal else None,
                           "mark_cents": price(mark_row, mark_key), "close_cents": price(close_row, close_key),
                           "mark_status": mark_row["status"], "mark_reason": mark_row["reason"],
                           "close_status": close_row["status"], "close_reason": close_row["reason"],
                           "event_rows": len(events_here), "event_stop_kinds": " ".join(stop_kinds),
                           "event_dependency_status": "STOP" if stop_kinds else "CONDITIONAL" if events_here else "NO_RECORDED_EVENT"})
    return result


def load_tape(repo):
    data, hashes = read_inputs(repo)
    calendar, windows = build_windows(rows(data[CALENDAR]), rows(data[SIGNALS]), rows(data[ACTIVE]))
    closes = []
    for year, path in CLOSES.items():
        yearly = rows(data[path])
        require(all(row["year"] == year for row in yearly), f"В файле закрытий есть строка другого старта {path}")
        closes.extend(yearly)
    marks, events = rows(data[MARKS]), rows(data[EVENTS])
    picked = first_rows(marks, closes, events, windows)
    return hashes, picked, {"calendar_rows": len(calendar), "first_sessions": len(windows), "paired_mark_keys": len(marks),
                            "daily_rows_checked": len(closes), "event_rows_checked": len(events),
                            "event_rows_stop_in_panel": sum(event["status"] == "STOP" for event in events),
                            "trading_transitions_each_start": 252}
