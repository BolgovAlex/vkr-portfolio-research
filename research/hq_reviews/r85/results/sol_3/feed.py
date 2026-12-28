"""Датированная проверка структурной зависимости событий R85."""

from bisect import bisect_left, bisect_right
from datetime import date
from hashlib import sha256
import importlib.util
from pathlib import Path


YEARS = ("2019", "2021")
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"
MARK_FIELDS = {"year", "signal", "security_id", "ordinal"}
ORDINALS = tuple(str(n) for n in range(1, 17))
SOURCE_FEED = Path("research/hq_reviews/r83/results/sol_3/feed.py")
SOURCE_SHA256 = "a92394c0a390b8b2517fa86a108698c125b1aee6cf27e6ee12dde842ea24f2c4"


class InvalidInput(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def _require(condition, key, reason):
    if not condition:
        raise InvalidInput(key, reason)


def _date(value, key):
    try:
        parsed = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise InvalidInput(key, "INVALID_DATE") from None
    _require(parsed.isoformat() == value, key, "INVALID_DATE")
    return parsed


class Calendar:
    """Известная сетка дат одного старта, включая неторговые даты."""

    def __init__(self, year, rows):
        _require(year in YEARS, "calendar/year", "UNKNOWN_START")
        self.year = year
        self.start = f"{int(year) - 1}-12-31"
        self.end = f"{year}-12-31"
        trading, signals = [], []
        expected = _date(self.start, "calendar").toordinal()
        for row in rows:
            _require(isinstance(row, dict), "calendar", "EXPECTED_CALENDAR_ROW")
            day = row.get("date")
            key = f"{year}/calendar/{day}"
            _require(row.get("year") == year, key, "WRONG_CALENDAR_START")
            parsed = _date(day, key)
            _require(parsed.toordinal() == expected and day <= self.end, key, "CALENDAR_GAP_OR_DUPLICATE")
            expected += 1
            _require(all(row.get(field) in ("0", "1") for field in ("trading", "settlement", "signal")),
                     key, "INVALID_CALENDAR_FLAGS")
            if row["trading"] == "1":
                trading.append(day)
            if row["signal"] == "1":
                _require(row["trading"] == "1", key, "SIGNAL_ON_NONTRADING_DATE")
                signals.append(day)
        _require(expected == _date(self.end, "calendar").toordinal() + 1
                 and len(trading) == 253 and len(signals) == 12
                 and trading[0] == signals[0] == self.start and trading[-1] == self.end,
                 f"{year}/calendar", "INCOMPLETE_R85_CALENDAR")
        self.trading = tuple(trading)
        self.signals = tuple(signals)
        self.trading_set = frozenset(trading)

    def cut(self, day):
        i = bisect_left(self.signals, day) - 1
        _require(day in self.trading_set and i >= 0, f"{self.year}/{day}", "NOT_A_DAILY_CLOSE")
        return i

    def payment_dates(self, planned, origin, key):
        if planned in (UNKNOWN, OUTSIDE):
            return planned, planned, planned
        _date(planned, key)
        _require(planned >= origin, key, "PAYMENT_PLAN_BEFORE_EVENT")
        if planned > self.end:
            return OUTSIDE, OUTSIDE, OUTSIDE
        pay_close = self.trading[bisect_left(self.trading, planned)]
        next_open = _strictly_after(self.trading, pay_close)
        first_signal = _strictly_after(self.signals, pay_close)
        return pay_close, next_open, first_signal


def _strictly_after(dates, pivot):
    i = bisect_right(dates, pivot)
    return dates[i] if i < len(dates) else OUTSIDE


def load_source_select(root):
    """Загрузить только закрепленную проверку ключей и событий R83."""
    path = Path(root) / SOURCE_FEED
    _require(path.is_file() and sha256(path.read_bytes()).hexdigest() == SOURCE_SHA256,
             SOURCE_FEED.as_posix(), "SOURCE_FEED_HASH_MISMATCH")
    spec = importlib.util.spec_from_file_location("r85_pinned_r83_sol3_feed", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.select


def _membership(rows, year, signal):
    key = f"{year}/{signal}/marks"
    _require(isinstance(rows, list), key, "MISSING_MARK_KEYS")
    seen, order = set(), {}
    for row in rows:
        _require(isinstance(row, dict) and row.keys() == MARK_FIELDS
                 and all(isinstance(value, str) for value in row.values()),
                 key, "INVALID_MARK_KEY_FIELDS")
        sid = row["security_id"]
        item_key = f"{key}/{sid}"
        _require((row["year"], row["signal"]) == (year, signal) and sid and sid == sid.strip(),
                 item_key, "MARK_OUTSIDE_SIGNAL")
        _require(sid not in seen, item_key, "DUPLICATE_MARK_CODE")
        seen.add(sid)
        ordinal = row["ordinal"]
        if ordinal:
            _require(ordinal in ORDINALS and ordinal not in order,
                     item_key, "INVALID_OR_DUPLICATE_MARK_ORDINAL")
            order[ordinal] = sid
    _require(len(order) == 16, key, "INCOMPLETE_ACTIVE_ORDINALS")
    return [order[i] for i in ORDINALS], seen


def _group(sid, active, prior):
    if sid in active:
        return "KEEP" if sid in prior else "NEW"
    return "EXIT" if sid in prior else "OLD"


def _condition(group, first):
    if group == "EXIT":
        return "PRIOR_POSITION_BEFORE_REQUIRED_EXIT" if first else "HELD_IF_REQUIRED_EXIT_FAILED"
    if group == "OLD":
        return "OUTSIDE_CURRENT_AND_PREVIOUS_COMPOSITION"
    if group == "NEW" and first:
        return "NEW_BEFORE_FIRST_TRADE"
    return "ACTIVE_HOLDING_POSSIBLE"


def _dated_events(events, active, prior, incoming, first, calendar):
    classified, schedules = [], []
    for row in events:
        sid, kind = row["security_id"], row["kind"]
        group = _group(sid, active, prior)
        possible = int(sid in incoming)
        supported = kind == "dividends" and row["status"] == "CONDITIONAL"
        scheduled = row["scheduled"] or UNKNOWN
        event = {
            "year": row["year"], "signal": row["signal"], "date": row["date"], "security_id": sid,
            "kind": kind, "group": group, "first": int(first), "incoming_possible": possible,
            "status": row["status"] or UNKNOWN, "unsupported": int(not supported),
            "scheduled": scheduled, "phase": "CLOSE", "source_rows": int(row["rows"]),
            "incoming_condition": _condition(group, first),
            "new_right_dependency": ("POSSIBLE_IF_POSITIVE" if possible else "EXCLUDED"),
            "actual_holding": UNKNOWN,
        }
        classified.append(event)
        if supported:
            key = f"{row['year']}/{row['date']}/{sid}/{kind}"
            close, opening, signal = calendar.payment_dates(scheduled, row["date"], key)
            schedules.append({
                "year": row["year"], "signal": row["signal"], "date": row["date"], "phase": "CLOSE",
                "security_id": sid, "kind": kind, "group_at_origin": group,
                "incoming_possible_at_origin": possible, "source_status": row["status"],
                "scheduled": scheduled, "plan_pay_close": close, "plan_available_open": opening,
                "plan_first_signal_cash": signal,
                "condition": "IF_RIGHT_ACCRUED" if possible else "NO_NEW_RIGHT_AT_ORIGIN",
                "actual_right_amount": UNKNOWN, "actual_payment_date": UNKNOWN,
                "actual_spendability": UNKNOWN,
            })
    return classified, schedules


def select(query, *, calendar, source_select):
    """Проверить одну сессию по ее наблюдениям и прежним ключам состава."""
    try:
        _require(isinstance(query, dict), "query", "EXPECTED_DATED_OBJECT")
        day, year, signal = (query.get(field) for field in ("date", "year", "signal"))
        _date(day, "query/date")
        key = f"{year}/{signal}/{day}"
        _require(year == calendar.year, key, "WRONG_CALENDAR_START")
        i = calendar.cut(day)
        _require(signal == calendar.signals[i], key, "SIGNAL_NOT_STRICTLY_BEFORE_CLOSE")
        window = query.get("schedule")
        _require(isinstance(window, dict), key, "MISSING_WINDOW")
        first_day = _strictly_after(calendar.trading, signal)
        end = calendar.signals[i + 1] if i + 1 < len(calendar.signals) else calendar.end
        _require((window.get("slot"), window.get("next_session"), window.get("end")) ==
                 (str(i + 1), first_day, end), key, "CALENDAR_WINDOW_MISMATCH")
        first = day == first_day
        active, known = _membership(query.get("marks"), year, signal)
        prev = query.get("previous_marks")
        _require(isinstance(prev, list), key, "MISSING_PREVIOUS_MARK_KEYS")
        if i:
            prior, old_keys = _membership(prev, year, calendar.signals[i - 1])
        else:
            _require(not prev, key, "PREVIOUS_MARKS_ON_EMPTY_START")
            prior, old_keys = [], set()
        current, previous = set(active), set(prior)
        _require(known == old_keys | current, key, "MARK_ROSTER_NOT_CUMULATIVE")
        checked = source_select({
            "year": year, "signal": signal, "date": day, "active": active, "schedule": window,
            "rows": query.get("rows"), "events": query.get("events"),
        })
        if checked["status"] != "OK":
            return checked
        payload = checked["payload"]
        observed = set(payload["ids"])
        if observed != known:
            differing_id = min(observed ^ known)
            raise InvalidInput(f"{key}/{differing_id}", "CLOSE_ROSTER_MISMATCH")
        incoming = previous if first else current | previous
        events, schedules = _dated_events(payload["events"], current, previous, incoming, first, calendar)
        return {
            "status": "OK", "year": year, "signal": signal, "date": day, "phase": "CLOSE",
            "previous_signal": calendar.signals[i - 1] if i else OUTSIDE, "first": int(first),
            "active": active, "previous_active": prior, "incoming_ids": sorted(incoming),
            "cumulative_ids_count": len(known), "event_rows_checked": sum(payload["coverage"].values()),
            "events": events, "rights_schedule": schedules,
        }
    except InvalidInput as exc:
        return {"status": "STOP", "issues": [exc.issue]}
