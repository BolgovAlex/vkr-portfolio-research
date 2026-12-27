"""Статическая сетка дат без применения дневной функции к рыночным строкам."""

from collections import Counter, defaultdict
import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json

from adapter import Calendar, OUTSIDE, Blocked, need


BASE = "research/hq_reviews/r81"
SOURCE = "d887d4f0f6c96e9dda334298c8bf450bb206435c"
MANIFEST = f"{BASE}/sol_2.sha256"
MANIFEST_DIGEST = "fa3bf25798412758837aa33cfc1ba8b271bbb45759cf808ce163231734a01cf8"
SCHEDULE = f"{BASE}/shared/schedule.csv"
ARTIFICIAL = f"{BASE}/shared/artificial.json"
PANEL = "research/hq_reviews/r80/panel"
YEARS = ("2019", "2020", "2021")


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
        return list(csv.DictReader(StringIO(pinned(path).decode("utf-8"))))

    calendar_rows = table(f"{PANEL}/calendar.csv")
    calendars = {year: [row for row in calendar_rows if row["year"] == year] for year in YEARS}
    schedule = table(SCHEDULE)
    market = {year: table(f"{PANEL}/closes_{year}.csv") for year in YEARS}
    events = table(f"{PANEL}/events.csv")
    artificial = json.loads(pinned(ARTIFICIAL))
    return calendars, schedule, market, events, artificial


def event_issue(row, calendar, when):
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
        return "UNCONFIRMED_PLAN_CLOSE"
    return None


def scope_counts(rows):
    reason_sets = Counter()
    for row in rows:
        reasons = []
        if not row["prices_ok"]:
            reasons.append("price")
        if not row["events_ok"]:
            reasons.append("events")
        if not row["release_ok"]:
            reasons.append("release")
        reason_sets["+".join(reasons) or "complete"] += 1
    return {
        "sessions": len(rows),
        "prices_ok": sum(row["prices_ok"] for row in rows),
        "events_ok": sum(row["events_ok"] for row in rows),
        "release_ok": sum(row["release_ok"] for row in rows),
        "all_ok": reason_sets["complete"],
        "incomplete": len(rows) - reason_sets["complete"],
        "prices_missing": sum(not row["prices_ok"] for row in rows),
        "event_conditions_missing": sum(not row["events_ok"] for row in rows),
        "release_outside": sum(not row["release_ok"] for row in rows),
        "prices_and_events_missing": sum(not row["prices_ok"] and not row["events_ok"] for row in rows),
        "prices_and_release_missing": sum(not row["prices_ok"] and not row["release_ok"] for row in rows),
        "events_and_release_missing": sum(not row["events_ok"] and not row["release_ok"] for row in rows),
        "all_three_missing": reason_sets["price+events+release"],
        "exact_reason_sets": dict(sorted(reason_sets.items())),
    }


def analyze(calendars, schedule, market, events):
    event_index = defaultdict(list)
    for row in events:
        event_index[tuple(row[field] for field in ("year", "signal", "date", "security_id"))].append(row)
    day_rows, gaps = [], []
    for year in YEARS:
        calendar = Calendar(year, calendars[year])
        need(len(calendar.trading) == 253 and len(calendar.signals) == 12, year, "Неполная сетка старта")
        windows = sorted((row for row in schedule if row["year"] == year), key=lambda row: int(row["slot"]))
        need([row["signal"] for row in windows] == list(calendar.signals)
             and [int(row["slot"]) for row in windows] == list(range(1, 13)),
             year, "Порядок окон расходится с календарем")
        active = defaultdict(dict)
        for row in market[year]:
            if not row["ordinal"]:
                continue
            signal, when, security = (row[field] for field in ("signal", "date", "security_id"))
            rank = int(row["ordinal"])
            key = f"{year}/{signal}/{when}/{security}"
            need(row["year"] == year and when in calendar.trading[1:] and calendar.owner(when) == signal,
                 key, "Строка вне своего окна")
            need(1 <= rank <= 16 and rank not in active[signal, when], key, "Неверный или повторный ранг")
            active[signal, when][rank] = row

        rank_sets = {}
        for window in windows:
            signal = window["signal"]
            sessions = [when for when in calendar.trading[1:] if calendar.owner(when) == signal]
            need(sessions and sessions[0] == window["next_session"] and sessions[-1] == window["end"],
                 f"{year}/{signal}", "Первая или последняя сессия окна расходится")
            for when in sessions:
                coordinates = {"year": year, "signal": signal, "date": when, "slot": int(window["slot"])}
                ranks = active[signal, when]
                need(set(ranks) == set(range(1, 17)), f"{year}/{signal}/{when}",
                     "Неполный набор рангов текущего состава", "UNKNOWN")
                identifiers = tuple(ranks[rank]["security_id"] for rank in range(1, 17))
                need(len(set(identifiers)) == 16 and identifiers == rank_sets.setdefault(signal, identifiers),
                     f"{year}/{signal}/{when}", "Подмена или дубль текущего состава")
                price_gaps, event_gaps = set(), set()
                for rank in range(1, 17):
                    row = ranks[rank]
                    security = row["security_id"]
                    key = (year, signal, when, security)
                    if row["status"] == "CONDITIONAL":
                        need(row["cents"].isascii() and row["cents"].isdecimal() and int(row["cents"]) > 0,
                             "/".join(key), "Некорректная условная цена")
                    else:
                        need(row["status"] == "UNKNOWN" and row["cents"] == "", "/".join(key),
                             "Несогласованный статус цены")
                        price_gaps.add(security)
                        gaps.append(coordinates | {"security_id": security, "dependency": "price",
                                                   "status": "UNKNOWN", "reason": row["reason"]})
                    registered = event_index[key]
                    kinds = {event["kind"] for event in registered}
                    need(len(registered) == int(row["event_rows"]) == len(kinds), "/".join(key),
                         "Расхождение счетчика или дубль действия")
                    for event in registered:
                        reason = event_issue(event, calendar, when)
                        if reason:
                            event_gaps.add(security)
                            gaps.append(coordinates | {"security_id": security, "dependency": "events",
                                                       "status": "STOP", "reason": reason})
                due, release = calendar.sale_dates(when)
                day_rows.append(coordinates | {
                    "active_keys": len(identifiers),
                    "prices_ok": not price_gaps, "events_ok": not event_gaps, "release_ok": release != OUTSIDE,
                    "static_ready": not (price_gaps or event_gaps) and release != OUTSIDE,
                    "unknown_price_keys": len(price_gaps), "unsupported_event_keys": len(event_gaps),
                    "settlement": due, "release_open": release,
                })
                if release == OUTSIDE:
                    reason = "NO_SECOND_SETTLEMENT_IN_START" if due == OUTSIDE else "NO_LATER_TRADING_OPEN_IN_START"
                    gaps.append(coordinates | {"security_id": None, "dependency": "release",
                                               "status": "OUTSIDE", "reason": reason})

    by_year = {year: scope_counts([row for row in day_rows if row["year"] == year]) for year in YEARS}
    scope = {
        "all": scope_counts(day_rows), "years": by_year,
        "failure_tallies": dict(sorted(Counter(row["dependency"] for row in gaps).items())),
        "settlement_outside": sum(row["settlement"] == OUTSIDE for row in day_rows),
        "known_settlement_but_release_outside": sum(
            row["release_open"] == OUTSIDE and row["settlement"] != OUTSIDE for row in day_rows
        ),
        "first_overlapping_issue": next((row for row in day_rows if not row["prices_ok"] and not row["events_ok"]), None),
        "year_end_examples": [
            next(row for row in day_rows if row["year"] == year and row["release_open"] == OUTSIDE)
            for year in YEARS
        ],
    }
    return scope, day_rows, gaps
