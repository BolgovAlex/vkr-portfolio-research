"""Датированная статика покрытия без переходов счета."""

from bisect import bisect_left
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass, replace
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from adapter import Calendar, OUTSIDE, YEARS, Blocked, need


BASE = "research/hq_reviews/r82"
SOURCE = "5f48def0e203157db950e670252e2c42d7cca26e"
MANIFEST = f"{BASE}/sol_2.sha256"
MANIFEST_DIGEST = "90deb8c0f76d7d7b4064fa9a5f34dea8b02033ba8cdb9213712d2392e1800ed6"
OLD_MODULE = "research/hq_reviews/r81/results/sol_2/adapter.py"
PANEL = "research/hq_reviews/r80/panel"
SCHEDULE = f"{BASE}/shared/schedule.csv"
CALENDAR = f"{BASE}/shared/calendar.csv"
EVENTS = f"{BASE}/shared/events.csv"


@dataclass(frozen=True)
class Inputs:
    calendars: dict
    windows: tuple
    market: tuple
    events: tuple


def load(root, verified):
    def read(path):
        try:
            return (root / path).read_bytes()
        except FileNotFoundError as exc:
            raise Blocked("UNKNOWN", path, "Закрепленный файл отсутствует") from exc

    raw = read(MANIFEST)
    need(sha256(raw).hexdigest() == MANIFEST_DIGEST, MANIFEST, "Несовпадение SHA-256")
    verified[MANIFEST] = MANIFEST_DIGEST
    pins = {}
    for line in raw.decode("utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        need(relative not in pins, relative, "Повтор в описи")
        pins[relative] = digest

    def pinned(path):
        data = read(path)
        digest = sha256(data).hexdigest()
        need(digest == pins.get(path), path, "Несовпадение SHA-256")
        verified[path] = digest
        return data

    def table(path):
        return tuple(csv.DictReader(StringIO(pinned(path).decode("utf-8"))))

    pinned(OLD_MODULE)
    calendar = table(CALENDAR)
    calendars = {year: [row for row in calendar if row["year"] == year] for year in YEARS}
    market = tuple(row for year in YEARS for row in table(f"{PANEL}/closes_{year}.csv"))
    inputs = Inputs(calendars, table(SCHEDULE), market, table(EVENTS))
    fixtures = {year: json.loads(pinned(f"{BASE}/shared/synthetic_{year}.json")) for year in YEARS}
    return inputs, fixtures


def indexed(rows, fields):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[field] for field in fields)].append(row)
    return dict(result)


def event_gap(row, calendar, when):
    if row["kind"] != "dividends" or row["status"] != "CONDITIONAL":
        return "UNSUPPORTED_EVENT"
    try:
        valid = Fraction(row["cash_usd"]) >= 0
    except (ValueError, ZeroDivisionError):
        valid = False
    if row["trading"] != "1" or not valid:
        return "UNCONFIRMED_AMOUNT_OR_DAY"
    planned = row["scheduled"]
    if planned != OUTSIDE and (planned not in calendar.flags or planned < when):
        return "UNCONFIRMED_PAYMENT_DATE"
    return None


class Tape:
    """Oбщая сетка известна, рыночные строки выбираются по одному дню."""

    def __init__(self, source):
        self.calendars = {year: Calendar(year, source.calendars[year]) for year in YEARS}
        self.windows = {}
        self.daily = indexed(source.market, ("year", "signal", "date"))
        self.events = indexed(source.events, ("year", "signal", "date", "security_id"))
        for year in YEARS:
            cal = self.calendars[year]
            rows = sorted((row for row in source.windows if row["year"] == year), key=lambda row: int(row["slot"]))
            need(len(cal.trading) == 253 and [row["signal"] for row in rows] == list(cal.signals)
                 and [int(row["slot"]) for row in rows] == list(range(1, 13)),
                 year, "Неполная календарная сетка")
            for row in rows:
                signal = row["signal"]
                sessions = [when for when in cal.trading if cal.owner(when) == signal]
                need(sessions and (sessions[0], sessions[-1]) == (row["next_session"], row["end"]),
                     f"{year}/{signal}", "Границы окна расходятся с календарем")
                self.windows[year, signal] = row

    def active_on(self, year, signal, when):
        rows = self.daily.get((year, signal, when), [])
        candidates = [row for row in rows if row["ordinal"]]
        need(len(candidates) == 16, f"{year}/{signal}/{when}", "Отсутствует полный ранг состава", "UNKNOWN")
        by_rank = {int(row["ordinal"]): row["security_id"] for row in candidates}
        need(set(by_rank) == set(range(1, 17)) and len(set(by_rank.values())) == 16,
             f"{year}/{signal}/{when}", "Несогласованные ранги или повторы состава")
        return tuple(by_rank[i] for i in range(1, 17))

    def daily_slice(self, year, signal, when):
        need(year in YEARS and (year, signal) in self.windows, f"{year}/{signal}", "Окно вне одного из стартов")
        cal = self.calendars[year]
        need(when in cal.trading[1:] and cal.owner(when) == signal,
             f"{year}/{signal}/{when}", "Сессия относится к другому окну")
        before = cal.signals[:cal.signals.index(signal)]
        cumulative = set()
        for prior in before:
            first = self.windows[year, prior]["next_session"]
            cumulative.update(self.active_on(year, prior, first))
        first = self.windows[year, signal]["next_session"]
        active = self.active_on(year, signal, when)
        need(active == self.active_on(year, signal, first), f"{year}/{signal}/{when}", "Подмена состава окна")
        active_set = set(active)
        cumulative.update(active)
        rows = self.daily.get((year, signal, when), [])
        keys = {row["security_id"] for row in rows}
        need(len(keys) == len(rows) and not (keys - cumulative), f"{year}/{signal}/{when}",
             "Повтор или посторонний ключ покрытия")
        need(keys == cumulative, f"{year}/{signal}/{when}", "Неполная выдача известных выпусков", "UNKNOWN")

        prices, stops = set(), set()
        gaps = []
        coordinates = {"year": year, "signal": signal, "date": when}
        for row in rows:
            security, key = row["security_id"], (year, signal, when, row["security_id"])
            common = coordinates | {"security_id": security, "scope": "active" if security in active_set else "prior"}
            if row["status"] == "CONDITIONAL":
                need(row["cents"].isascii() and row["cents"].isdecimal() and int(row["cents"]) > 0,
                     "/".join(key), "Некорректная условная цена")
            else:
                need(row["status"] == "UNKNOWN" and row["cents"] == "", "/".join(key), "Несогласованный статус цены")
                prices.add(security)
                gaps.append(common | {
                    "field": "price", "status": "UNKNOWN", "reason": row["reason"],
                    "dependent_if": "Положительный входящий остаток или поданная заявка",
                })
            events = self.events.get(key, [])
            need(len(events) == int(row["event_rows"]) == len({event["kind"] for event in events}),
                 "/".join(key), "Расхождение счетчика или повтор действия")
            for event in events:
                reason = event_gap(event, cal, when)
                if reason:
                    stops.add(security)
                    gaps.append(common | {
                        "field": "event", "status": "STOP", "reason": reason,
                        "dependent_if": "Положительный остаток до сделок на дату события",
                    })
        i = bisect_left(cal.signals, when)
        next_signal = cal.signals[i] if i < len(cal.signals) else "NO_DECISION"
        return coordinates | {
            "next_signal": next_signal, "active": len(active), "cumulative": len(cumulative),
            "missing_active": len(prices & active_set), "missing_all": len(prices),
            "stops_active": len(stops & active_set), "stops_all": len(stops),
            "overlap_active": len(prices & stops & active_set), "overlap_all": len(prices & stops),
        }, gaps


def counts(rows, group):
    states = Counter()
    for row in rows:
        modes = (bool(row[f"missing_{group}"]), bool(row[f"stops_{group}"]))
        state = {(True, True): "both", (True, False): "price_only",
                 (False, True): "event_only", (False, False): "complete"}[modes]
        states[state] += 1
    return {
        "sessions": len(rows),
        "keys": sum(row["active" if group == "active" else "cumulative"] for row in rows),
        "missing_price_keys": sum(row[f"missing_{group}"] for row in rows),
        "unsupported_event_keys": sum(row[f"stops_{group}"] for row in rows),
        "same_key_both": sum(row[f"overlap_{group}"] for row in rows),
        "incomplete_sessions": len(rows) - states["complete"],
        **{kind: states[kind] for kind in ("complete", "price_only", "event_only", "both")},
        "first_gap": next((row["date"] for row in rows if row[f"missing_{group}"] or row[f"stops_{group}"]), None),
    }


def physical_prefix(inputs, year, cutoff):
    kept, removed = {}, {}
    with TemporaryDirectory(prefix="r82-prefix.") as temp:
        for field in ("market", "events"):
            rows = getattr(inputs, field)
            path = Path(temp) / (field + ".csv")
            subset = [row for row in rows if row["year"] == year and row["date"] <= cutoff]
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(subset)
            with path.open(encoding="utf-8", newline="") as stream:
                kept[field] = tuple(csv.DictReader(stream))
            removed[f"{field}_rows_removed"] = len(rows) - len(subset)
            removed[f"future_{field}_rows_removed_in_start"] = sum(
                row["year"] == year and row["date"] > cutoff for row in rows
            )
    return replace(inputs, **kept), removed


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def analyze(inputs):
    tape = Tape(inputs)
    sessions, gaps, proofs, windows = [], [], [], []
    for year in YEARS:
        cal = tape.calendars[year]
        for when in cal.trading[1:]:
            row, problems = tape.daily_slice(year, cal.owner(when), when)
            sessions.append(row)
            gaps.extend(problems)
        for signal in cal.signals:
            window = tape.windows[year, signal]
            selected = [row for row in sessions if row["year"] == year and row["signal"] == signal]
            a, cumulative = (counts(selected, group) for group in ("active", "all"))
            windows.append({
                "year": year, "slot": int(window["slot"]), "signal": signal,
                "first_date": window["next_session"], "end": window["end"], "sessions": len(selected),
                "active_keys": a["keys"], "cumulative_keys": cumulative["keys"],
                "incomplete_active": a["incomplete_sessions"], "incomplete_all": cumulative["incomplete_sessions"],
                "first_gap_active": a["first_gap"], "first_gap_all": cumulative["first_gap"],
            })
        for when in (cal.trading[80], cal.signals[5]):
            signal = cal.owner(when)
            prefix, removed = physical_prefix(inputs, year, when)
            expected, actual = tape.daily_slice(year, signal, when), Tape(prefix).daily_slice(year, signal, when)
            need(expected == actual and all(removed[f"future_{k}_rows_removed_in_start"] > 0 for k in ("market", "events")),
                 f"{year}/{signal}/{when}", "Отсечение будущих строк меняет выдачу")
            proofs.append({"year": year, "signal": signal, "date": when, "response_sha256": digest(actual),
                           "verification": "PASS", **removed})
    grouped = {year: [row for row in sessions if row["year"] == year] for year in YEARS}
    grouped["both"] = sessions
    summary = {
        year: {group: counts(rows, group) for group in ("active", "all")}
        for year, rows in grouped.items()
    }
    return summary, {"sessions.csv": sessions, "windows.csv": windows,
                     "static_dependencies.csv": gaps, "static_prefix_checks.csv": proofs}
