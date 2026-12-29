"""Две расчетные сессии после сделки на календаре каждого старта."""

from bisect import bisect_left, bisect_right
from datetime import date


KEY = ("year", "signal", "date", "security_id")
UNKNOWN = "UNKNOWN"
OUTSIDE = "OUTSIDE"


class InvalidInput(ValueError):
    def __init__(self, key, reason):
        super().__init__(f"{key} {reason}")
        self.issue = {"key": key, "reason": reason}


def row_key(row):
    return tuple(row[name] for name in KEY)


def require(condition, key, reason):
    if not condition:
        raise InvalidInput("/".join(key) if isinstance(key, tuple) else key, reason)


def iso(value, key):
    try:
        result = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise InvalidInput(key, "INVALID_DATE") from None
    require(result.isoformat() == value, key, "INVALID_DATE")
    return result


class Calendar:
    def __init__(self, year, rows):
        start = f"{int(year) - 1}-12-31"
        self.year = year
        self.end = f"{year}-12-31"
        days = {}
        expected = iso(start, "calendar").toordinal()
        for row in rows:
            day = row["date"]
            key = (year, day)
            require(row["year"] == year and iso(day, "/".join(key)).toordinal() == expected
                    and day <= self.end, key, "CALENDAR_KEY_OR_GAP")
            require(all(row[k] in ("0", "1") for k in ("trading", "settlement", "signal")),
                    key, "INVALID_CALENDAR_FLAG")
            days[day] = row["trading"], row["settlement"]
            expected += 1
        self.trading = tuple(day for day, flags in days.items() if flags[0] == "1")
        self.settlement = tuple(day for day, flags in days.items() if flags[1] == "1")
        self.signals = tuple(row["date"] for row in rows if row["signal"] == "1")
        require(expected == iso(self.end, "calendar").toordinal() + 1 and len(self.trading) == 253
                and len(self.signals) == 12 and self.trading[0] == self.signals[0] == start
                and self.trading[-1] == self.end and set(self.signals) <= set(self.trading),
                year, "INCOMPLETE_R88_CALENDAR")
        self.days = days

    def signal_for(self, day):
        i = bisect_left(self.signals, day) - 1
        require(i >= 0 and day in self.days and self.days[day][0] == "1",
                (self.year, day), "EVENT_NOT_ON_DAILY_CLOSE")
        return self.signals[i]

    def _settle(self, trade):
        i = bisect_right(self.settlement, trade)
        first = self.settlement[i] if i < len(self.settlement) else OUTSIDE
        second = self.settlement[i + 1] if i + 1 < len(self.settlement) else OUTSIDE
        return first, second

    def check(self, event_date, record):
        self.signal_for(event_date)
        if not record or record == OUTSIDE:
            return {
                "first_late_trade": "", "calendar_match": UNKNOWN, "previous_eligible_trade": "",
                "previous_first_settlement": "", "previous_t2": "", "late_first_settlement": "",
                "late_t2": "", "naive_previous_trade": "", "naive_match": UNKNOWN,
                "nontrading_dates": "", "trading_nonsettlement_dates": "",
                "calendar_reason": "RECORD_OUTSIDE" if record == OUTSIDE else "RECORD_ABSENT",
            }
        require(record in self.days, (self.year, event_date), "RECORD_OUTSIDE_CALENDAR")
        n_at_record = bisect_right(self.settlement, record)
        if n_at_record >= 2:
            cutoff = bisect_left(self.trading, self.settlement[n_at_record - 2])
        else:
            cutoff = 0
        previous = self.trading[cutoff - 1] if cutoff else ""
        late = self.trading[cutoff] if cutoff < len(self.trading) else ""
        previous_first, previous_t2 = self._settle(previous) if previous else ("", "")
        late_first, late_t2 = self._settle(late) if late else ("", "")
        i = bisect_left(self.trading, record)
        naive = self.trading[i - 1] if i else ""
        have_bracket = bool(previous and late)
        relevant = [(d, flags) for d, flags in self.days.items() if previous and previous < d <= record]
        return {
            "first_late_trade": late, "calendar_match": ("MATCH" if late == event_date else "CONFLICT")
            if have_bracket else UNKNOWN,
            "previous_eligible_trade": previous, "previous_first_settlement": previous_first,
            "previous_t2": previous_t2, "late_first_settlement": late_first, "late_t2": late_t2,
            "naive_previous_trade": naive, "naive_match": ("MATCH" if naive == event_date else "CONFLICT")
            if naive else UNKNOWN,
            "nontrading_dates": "|".join(day for day, flags in relevant if flags[0] == "0"),
            "trading_nonsettlement_dates": "|".join(day for day, flags in relevant if flags == ("1", "0")),
            "calendar_reason": "REGULAR_T2_BRACKET" if have_bracket else "BRACKET_OUTSIDE_CALENDAR",
        }
