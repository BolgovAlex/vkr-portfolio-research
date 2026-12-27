"""Доступ к текущим отметкам и событиям по раздельным фазам."""

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import date
from fractions import Fraction

from source import TapeIssue, YEARS, check


def iso(raw, key, scope):
    try:
        parsed = date.fromisoformat(raw)
    except (ValueError, TypeError) as exc:
        raise TapeIssue("STOP", key, "invalid calendar date", scope) from exc
    check(parsed.isoformat() == raw, key, "noncanonical calendar date", scope)
    return parsed


def integer(raw, key, field, scope):
    check(isinstance(raw, str) and raw.isascii() and raw.isdecimal(), key, f"invalid {field}", scope)
    return int(raw)


def index(rows, *fields):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row.get(field) for field in fields)].append(dict(row))
    return dict(result)


def state(entries):
    codes = {entry["status"] for entry in entries}
    if "STOP" in codes:
        return "STOP"
    if "UNKNOWN" in codes:
        return "UNKNOWN"
    return "OK"


class Calendar:
    """Известные календарные поля, независимо от покрытия рынка."""

    def __init__(self, rows, signals):
        self.days = {year: {} for year in YEARS}
        for row in rows:
            year, day = row["year"], row["date"]
            key = (year, day)
            iso(day, key, "calendar")
            check(year in self.days and day not in self.days[year], key, "duplicate or foreign date", "calendar")
            fields = ("trading", "settlement", "signal")
            check(all(row[field] in ("0", "1") for field in fields), key, "invalid calendar flag", "calendar")
            self.days[year][day] = {field: row[field] == "1" for field in fields}

        listed = index(signals, "year", "signal")
        if any(year not in YEARS for year, _ in listed):
            raise TapeIssue("STOP", "signals", "foreign signal year", "calendar")
        self.trading, self.settling, self.signals = {}, {}, {}
        self.daily_keys = []
        for year, by_day in self.days.items():
            ordered = sorted(by_day)
            check(bool(ordered), year, "missing year calendar", "calendar")
            initial = f"{int(year) - 1}-12-31"
            end = "2020-12-30" if year == "2020" else f"{year}-12-31"
            check((ordered[0], ordered[-1]) == (initial, end), year, "wrong calendar endpoints", "calendar")
            for previous, current in zip(ordered, ordered[1:]):
                check(
                    (date.fromisoformat(current) - date.fromisoformat(previous)).days == 1,
                    (year, previous, current), "missing calendar date", "calendar",
                )
            trading = tuple(day for day in ordered if by_day[day]["trading"])
            settling = tuple(day for day in ordered if by_day[day]["settlement"])
            marked = tuple(day for day in ordered if by_day[day]["signal"])
            declared = tuple(sorted(day for y, day in listed if y == year))
            check(len(marked) == 12 and marked == declared, year, "signal dates differ from calendar", "calendar")
            check(
                all(len(listed[year, day]) == 1 and by_day[day]["trading"] for day in marked),
                year, "duplicate or nontrading signal", "calendar",
            )
            check(len(trading) == 253 and trading[0] == initial and trading[-1] == end and marked[0] == initial,
                  year, "wrong trading calendar", "calendar")
            self.trading[year], self.settling[year], self.signals[year] = trading, settling, marked
            for day in trading[1:]:
                self.daily_keys.append((year, self.owner(year, day), day))

    def owner(self, year, day):
        i = bisect_left(self.signals[year], day)
        return self.signals[year][i - 1] if i else None

    def context(self, year, day):
        trading = self.trading[year]
        i, after = bisect_left(trading, day), bisect_right(trading, day)
        return {
            "date": day, **self.days[year][day],
            "previous_trading": trading[i - 1] if i else None,
            "next_trading": trading[after] if after < len(trading) else None,
        }

    def sale_t_plus_2(self, year, day):
        settling, trading = self.settling[year], self.trading[year]
        i = bisect_right(settling, day)
        candidates = settling[i:i + 2]
        due = candidates[1] if len(candidates) == 2 else None
        next_open = None
        if due is not None:
            j = bisect_right(trading, due)
            next_open = trading[j] if j < len(trading) else None
        return {
            "status": "OK" if next_open is not None else "OUTSIDE",
            "settlement_days_found": list(candidates),
            "settlement_status": "OK" if due is not None else "OUTSIDE",
            "settlement_date": due,
            "available_open_status": "OK" if next_open is not None else "OUTSIDE",
            "available_open": next_open,
        }


class Tape:
    def __init__(self, rows):
        self.schedule = Calendar(rows.calendar, rows.signals)
        self._active = index(rows.active, "year", "signal")
        self._marks = index(rows.marks, "year", "signal", "security_id")
        self._closes = index(rows.closes, "year", "signal", "date", "security_id")
        self._events = index(rows.events, "year", "signal", "date", "security_id")

    def _active_at(self, year, signal):
        key = (year, signal)
        rows = self._active.get(key, [])
        check(len(rows) == 16, key, "expected exactly 16 active rows", "active composition")
        current = {}
        for row in rows:
            with_id = row.get("security_id")
            ordinal = integer(row.get("ordinal"), key, "ordinal", "active composition")
            check(
                1 <= ordinal <= 16 and ordinal not in current.values() and isinstance(with_id, str)
                and bool(with_id) and with_id not in current and row.get("replaced") in ("0", "1"),
                key, "invalid or duplicate active key", "active composition",
            )
            current[with_id] = ordinal
        return current

    def _scope(self, year, signal, security_ids):
        check(isinstance(year, str) and year in YEARS, year, "unknown start year", "request")
        sigs = self.schedule.signals[year]
        check(isinstance(signal, str) and signal in sigs, (year, signal), "signal outside start", "request")
        position = sigs.index(signal)
        current = self._active_at(year, signal)
        earlier = set()
        for old in sigs[:position]:
            earlier.update(self._active_at(year, old))
        cumulative = set(current) | earlier
        if security_ids is None:
            keys = sorted(current, key=current.__getitem__) + sorted(cumulative - current.keys())
        else:
            check(isinstance(security_ids, (list, tuple)), (year, signal), "expected a list of securities", "request")
            keys = list(security_ids)
            seen = set()
            for security in keys:
                check(isinstance(security, str) and security in cumulative, (year, signal, security),
                      "security outside dated scope", "request")
                check(security not in seen, (year, signal, security), "duplicate requested security", "request")
                seen.add(security)
        return keys, current, position + 1

    def signal_slice(self, year, signal, security_ids=None):
        """Отметки сигнала и известные даты, без дневных цен и действий."""
        return self._slice("signal", year, signal, signal, security_ids)

    def daily_slice(self, year, signal, day, security_ids=None):
        """Только указанное закрытие и события дня в его собственном окне."""
        return self._slice("daily", year, signal, day, security_ids)

    def _slice(self, phase, year, signal, day, security_ids):
        context = {"phase": phase, "year": year, "signal": signal, "date": day}
        try:
            check(isinstance(year, str) and year in YEARS, year, "unknown start year", "request")
            if phase == "daily":
                on_tape = isinstance(day, str) and day in self.schedule.trading[year][1:]
                check(on_tape, (year, day), "date outside transition calendar", "request")
                check(self.schedule.owner(year, day) == signal, (year, signal, day), "stale or foreign window", "request")
            keys, active, interval = self._scope(year, signal, security_ids)
        except TapeIssue as error:
            return context | {"status": error.fields["status"], "issue": error.fields}

        entries = [self._entry(phase, year, signal, day, security, active.get(security)) for security in keys]
        coverage = {
            "requested": len(entries),
            "active_requested": sum(item["ordinal"] is not None for item in entries),
            "historical_requested": sum(item["ordinal"] is None for item in entries),
            "conditional_prices": sum(item["price"]["status"] == "CONDITIONAL" for item in entries),
            "unknown_prices": sum(item["price"]["status"] == "UNKNOWN" for item in entries),
            "stopped_keys": sum(item["status"] == "STOP" for item in entries),
        }
        result = context | {
            "status": state(entries), "window_index": interval,
            "calendar": self.schedule.context(year, day), "coverage": coverage, "entries": entries,
        }
        if phase == "daily":
            result["sale_t_plus_2"] = self.schedule.sale_t_plus_2(year, day)
        return result

    def _entry(self, phase, year, signal, day, security, ordinal):
        label = {"security_id": security, "ordinal": ordinal}
        key = (year, signal, security) if phase == "signal" else (year, signal, day, security)
        rows = (self._marks if phase == "signal" else self._closes).get(key, [])
        try:
            price = self._price(key, rows, ordinal)
        except TapeIssue as error:
            price = error.fields | {"cents": None, "rows": None}
        result = label | {"price": price, "status": state([price])}
        if phase == "daily":
            try:
                check(price['status'] != 'STOP', key, 'invalid close key blocks events', 'events')
                events = self._actions(key, rows)
            except TapeIssue as error:
                events = error.fields | {"items": []}
            result = result | {"event_index": events, "status": state([price, events])}
        return result

    @staticmethod
    def _price(key, rows, ordinal):
        if not rows:
            return {"status": "UNKNOWN", "reason": "MISSING_PRICE_ROW", "cents": None, "rows": None}
        check(len(rows) == 1, key, "duplicate price key", "price")
        row = rows[0]
        expected = "" if ordinal is None else str(ordinal)
        check(row.get("ordinal") == expected, key, "ordinal differs from dated composition", "price")
        count = integer(row.get("rows"), key, "source rows", "price")
        tag, why, cents = (row.get(field) for field in ("status", "reason", "cents"))
        if tag == "CONDITIONAL":
            value = integer(cents, key, "cents", "price")
            check(value > 0 and count > 0 and why == "OK", key, "invalid conditional price", "price")
            return {"status": tag, "reason": why, "cents": value, "rows": count}
        check(
            tag == "UNKNOWN" and cents == "" and
            ((why == "ABSENT" and count == 0) or (why == "BASIS" and count > 0)),
            key, "contradictory price status", "price",
        )
        return {"status": tag, "reason": why, "cents": None, "rows": count}

    def _actions(self, key, close_rows):
        if not close_rows:
            return {"status": "UNKNOWN", "reason": "MISSING_EVENT_COVERAGE", "items": []}
        check(len(close_rows) == 1, key, "duplicate close prevents event coverage", "events")
        rows = self._events.get(key, [])
        expected = integer(close_rows[0].get("event_rows"), key, "event rows", "events")
        check(len(rows) == expected, key, "event count differs from close row", "events")
        items, seen = [], set()
        for row in rows:
            kind, tag = row.get("kind"), row.get("status")
            check(kind in ("dividends", "splits") and kind not in seen and row.get("trading") == "1",
                  key, "invalid or duplicate event key", "events")
            seen.add(kind)
            count = integer(row.get("rows"), key, "event source rows", "events")
            check(count > 0, key, "empty event source", "events")
            info = {"kind": kind, "status": tag, "rows": count, "cash_usd_per_share": None, "scheduled": None}
            if kind == "dividends" and tag == "CONDITIONAL":
                amount, deadline = row.get("cash_usd"), row.get("scheduled")
                try:
                    valid_amount = Fraction(amount) >= 0
                except (ValueError, TypeError, ZeroDivisionError):
                    valid_amount = False
                check(valid_amount, key, "invalid conditional event amount", "events")
                if deadline != "OUTSIDE":
                    iso(deadline, key, "events")
                info = info | {"cash_usd_per_share": amount, "scheduled": deadline}
            else:
                check(tag == "STOP", key, "unexpected event status", "events")
            items.append(info)
        stopped = any(item["status"] == "STOP" for item in items)
        return {
            "status": "STOP" if stopped else "CONDITIONAL" if items else "NO_RECORD",
            "reason": "UNSUPPORTED_EVENT" if stopped else "OK",
            "event_rows": len(items),
            "items": items,
        }
