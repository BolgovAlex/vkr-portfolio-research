"""Проверка фаз, датированных сочетаний и границы видимости R72"""

from collections import defaultdict
from hashlib import sha256
import json

from adapter import KEY, iso, process


PRICE_FIELDS = ("source_cents", "m0_cents", "m1_cents", "m2_cents")
PHASES = ("signal", "close", "execution", "conditional_close")


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def key_of(row):
    return tuple(row[name] for name in KEY)


def index(rows, name, key=key_of):
    result = {}
    for row in rows:
        item = key(row)
        require(item not in result, (name, "duplicate", item))
        result[item] = row
    return result


class Calendar:
    def __init__(self, windows, sessions, universe):
        ordered = index(windows, "windows", lambda r: r["signal"])
        self.execution = {s: r["execution"] for s, r in ordered.items()}
        days = defaultdict(list)
        items = defaultdict(dict)
        session_dates = []
        for row in sessions:
            days[row["signal"]].append(row["date"])
            session_dates.append(row["date"])
        for row in universe:
            signal, sid = (row[k] for k in ("signal", "security_id"))
            require(sid not in items[signal] and row["active"] in ("0", "1"), (signal, sid, "universe"))
            items[signal][sid] = row["active"] == "1"
        require(days.keys() == items.keys() == ordered.keys() and len(ordered) == 12, "calendar window keys")
        require(len(session_dates) == 252 and session_dates == sorted(set(session_dates)), "calendar sessions")
        self.signals = list(ordered)
        require(self.signals == ["2019-12-31", *(row["end"] for row in windows[:-1])]
                and session_dates[-1] == "2020-12-30", "calendar boundaries")
        for signal, window in ordered.items():
            known = int(window["known"])
            path = days[signal]
            require(signal < path[0] and (path[0], path[-1]) == (window["execution"], window["end"])
                    and len(path) == int(window["sessions"]), (signal, "window dates"))
            require(len(items[signal]) == known and sum(items[signal].values()) == int(window["active"])
                    and known * len(path) == int(window["daily_keys"]), (signal, "universe totals"))
        self.days = {signal: days[signal] for signal in self.signals}
        self.issues = {signal: items[signal] for signal in self.signals}


def positive_cents(value):
    return isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0


def valid_amounts(row, allowed):
    status = row.get("status")
    if status not in allowed:
        return False
    if status == "UNKNOWN":
        return all(row.get(field) == "" for field in PRICE_FIELDS)
    return all(positive_cents(row.get(field)) for field in PRICE_FIELDS)


def qualify(close, event, proposal, conditional_close, through):
    """Проверить видимый срез и комплектность пары. Цену не подставлять"""
    if not isinstance(close, dict) or close.get("phase") != "close" or not all(iso(d) for d in (close.get("date"), through)):
        return dict(status="STOP", reason="EXPECTED_DATED_CLOSE")
    key = tuple(close.get(field) for field in KEY)
    if key[1] > through:
        return dict(status="STOP", reason="FUTURE_CLOSE")
    if not iso(key[0]) or key[1] <= key[0]:
        return dict(status="STOP", reason="CLOSE_OUTSIDE_WINDOW")
    if not valid_amounts(close, ("OK", "UNKNOWN")):
        return dict(status="STOP", reason="ORDINARY_PRICE_STATUS_CONFLICT")
    result = process(dict(zip(KEY, key), op="event_map", base_status=close["status"], event=event, proposal=proposal))
    if result["status"] != "OK":
        return result
    if result["candidate"] != (conditional_close is not None):
        return dict(status="STOP", reason="INCOMPLETE_PRICE_AND_EVENT_PAIR")
    if result["candidate"] and (not isinstance(conditional_close, dict) or conditional_close.get("phase") != "conditional_close"
                                or tuple(conditional_close.get(k) for k in KEY) != key
                                or not valid_amounts(conditional_close, ("SCENARIO_ONLY",))):
        return dict(status="STOP", reason="CONDITIONAL_CLOSE_CONFLICT")
    return result


def price_index(rows, calendar):
    phases = {phase: {} for phase in PHASES}
    for row in rows:
        phase = row["phase"]
        key = key_of(row)
        require(phase in phases, (key, "price phase"))
        require(key not in phases[phase], (phase, key, "duplicate price"))
        allowed = ("SCENARIO_ONLY",) if phase == "conditional_close" else ("OK", "UNKNOWN")
        require(valid_amounts(row, allowed), (phase, key, "price fields"))
        phases[phase][key] = row
    expected_marks = {(s, s, sid) for s in calendar.signals for sid in calendar.issues[s]}
    expected_closes = {(s, d, sid) for s in calendar.signals for d in calendar.days[s] for sid in calendar.issues[s]}
    require(phases["signal"].keys() == expected_marks and phases["close"].keys() == expected_closes, "price grid")
    require(phases["execution"].keys() == {k for k in expected_closes if k[1] == calendar.execution[k[0]]}, "execution grid")
    for key, row in phases["execution"].items():
        reference = phases["close"][key]
        require(all(row[k] == reference[k] for k in ("status", *PRICE_FIELDS)), (key, "execution differs from close"))
    return phases


def mapped_closes(closes, events, proposals, separate, through=None):
    mapped = {}
    for key, row in closes.items():
        date_limit = key[1] if through is None else through
        result = qualify(row, events.get(key), proposals.get(key), separate.get(key), date_limit)
        require(result["status"] == "OK", (key, result.get("reason")))
        mapped[key] = result
    return mapped


def verify_layout(phases, events, proposals, layout, coverage):
    closes, candidates = (phases[k] for k in ("close", "conditional_close"))
    require(closes.keys() == layout.keys() == coverage.keys(), "layout projection keys")
    require(events.keys() <= closes.keys(), "event outside close grid")
    require(proposals.keys() == candidates.keys() and len(candidates) == 3, "conditional price pair keys")
    require(candidates.keys() <= events.keys() and not (candidates.keys() & phases["execution"].keys()), "conditional scope")
    for key, row in layout.items():
        base = closes[key]["status"]
        observed = key in events
        evidence = "REPORTED" if observed else "NO_SOURCE_ROW"
        require((coverage[key]["source_observation"], coverage[key]["event_rows"]) == (evidence, str(int(observed))),
                (key, "coverage"))
        require(base == row["admissible"], (key, "layout close status"))
        if observed:
            event = events[key]
            require(all(event[field].lower() == row[field] for field in ("cash_failure", "basis_failure")), (key, "failure flags"))
            if event["cash_failure"] == "True" or event["basis_failure"] == "True":
                require(base == "UNKNOWN" and event["usability"] == "STOP", (key, "source failure must remain unresolved"))


def prefix_report(calendar, price_rows, events, proposals, prefix_manifest, full):
    """Подать на соединение физически обрезанные словари первых двух окон"""
    checks = []
    for signal in calendar.signals[:2]:
        for phase, boundary in (("signal", signal), ("next_close", calendar.execution[signal])):
            prices = [row for row in price_rows if row["date"] <= boundary]
            require(len(prices) == int(prefix_manifest[boundary]["rows"]), (boundary, "published prefix count"))
            actual_closes = index((row for row in prices if row["phase"] == "close"), "prefix close")
            candidate_closes = index((row for row in prices if row["phase"] == "conditional_close"), "prefix conditional close")
            eligible_events = {k: v for k, v in events.items() if k[1] <= boundary}
            eligible_proposals = {k: v for k, v in proposals.items() if k[1] <= boundary}
            visible = mapped_closes(actual_closes, eligible_events, eligible_proposals, candidate_closes, boundary)
            require(visible == {k: v for k, v in full.items() if k[1] <= boundary}, (boundary, "dated prefix differs"))
            canonical = json.dumps(sorted(visible.items()), ensure_ascii=True, separators=(",", ":"), sort_keys=True)
            checks.append(dict(signal=signal, boundary_phase=phase, through=boundary, price_rows=len(prices),
                               daily_rows=len(visible), event_rows=len(eligible_events), proposals=len(eligible_proposals),
                               projected_map_sha256=sha256(canonical.encode()).hexdigest(), status="OK"))
    return checks
