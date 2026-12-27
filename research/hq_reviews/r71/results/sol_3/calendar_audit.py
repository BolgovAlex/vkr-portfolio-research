"""Связи ключей и дат R71 без позиций и стоимостей бумаг"""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import date


KEY = ("signal", "date", "security_id")
UNKNOWN = "UNKNOWN"


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP {reason}")


def key_of(row):
    return tuple(row[name] for name in KEY)


def index_rows(rows, name, key=key_of):
    result = {}
    for row in rows:
        item = key(row)
        require(item not in result, (name, "duplicate", item))
        result[item] = row
    return result


def iso(day):
    try:
        return date.fromisoformat(day).isoformat() == day
    except (ValueError, TypeError):
        return False


def known(value):
    return value not in (None, "", UNKNOWN)


class Calendar:
    def __init__(self, windows, sessions, scale):
        self.execution = {r["signal"]: r["execution"] for r in windows}
        self.signals = list(self.execution)
        self.next_closes = set(self.execution.values())
        self.owner = {r["date"]: r["signal"] for r in sessions}
        self.days = list(self.owner)
        self.rank = {day: i for i, day in enumerate(self.days)}
        require(len(self.signals) == len(self.next_closes) == len(windows) == 12, "windows")
        require(len(self.days) == len(sessions) == 252, "sessions")
        require(all(iso(day) for day in [*self.signals, *self.days]), "date format")
        require(self.days == sorted(self.days) and self.signals == sorted(self.signals), "calendar order")
        require((self.signals[0], self.days[-1]) == ("2019-12-31", "2020-12-30"), "endpoints")
        require(self.signals == [self.signals[0], *(r["end"] for r in windows[:-1])], "window boundaries")
        by_signal = defaultdict(list)
        for day, signal in self.owner.items():
            by_signal[signal].append(day)
        require(by_signal.keys() == self.execution.keys(), "session signals")
        for window in windows:
            signal = window["signal"]
            days = by_signal[signal]
            require(len(days) == int(window["sessions"]) and signal < days[0]
                    and (days[0], days[-1]) == (window["execution"], window["end"]), (signal, "window dates"))
        dates = [self.signals[0], *self.days]
        expected = [(str(i), d, str(int(d in self.execution)), str(int(d in self.next_closes))) for i, d in enumerate(dates)]
        grouped = defaultdict(list)
        for row in scale:
            grouped[row["regime"]].append(tuple(row[k] for k in ("t", "date", "signal", "next_close")))
        require(grouped.keys() == {"0", "1", "2"} and all(rows == expected for rows in grouped.values()), "scale calendar")

    def opening(self, raw, *, strict=False):
        pos = bisect_right(self.days, raw) if strict else bisect_left(self.days, raw)
        return self.days[pos] if pos < len(self.days) else None

    def payment(self, origin, scheduled):
        """Дата модельного закрытия по плану, без вывода о брокерском зачислении"""
        close, spending, signal = None, None, None
        if not known(scheduled):
            status = UNKNOWN
        elif not iso(scheduled) or scheduled < origin:
            status = "STOP"
        else:
            close = self.opening(scheduled)
            if close is None:
                status = "OUTSIDE_HORIZON"
            else:
                status = "ON_SCHEDULE" if close == scheduled else "NEXT_SESSION"
                spending = self.opening(close, strict=True)
                index = bisect_left(self.signals, close)
                if index < len(self.signals):
                    signal = self.signals[index]
        opening_status = status
        signal_status = status
        if close is not None:
            opening_status = "OK" if spending is not None else "OUTSIDE_HORIZON"
            signal_status = "OK" if signal is not None else "OUTSIDE_SCHEDULE"
        return dict(plan_calendar_status=status, model_payment_close=close,
                    payment_on_origin=close == origin, payment_on_signal=close in self.execution,
                    payment_on_next_close=close in self.next_closes, model_first_open_after_payment=spending,
                    model_first_open_status=opening_status, model_first_possible_signal=signal,
                    model_first_possible_execution=self.execution.get(signal), model_funding_signal_status=signal_status)


def layouts(calendar, sources):
    """Проверить общую сетку, покрытие и отдельное представление дробления"""
    universe = index_rows(sources["universe"], "universe", lambda r: (r["signal"], r["security_id"]))
    by_signal = defaultdict(set)
    for signal, sid in universe:
        by_signal[signal].add(sid)
    require(by_signal.keys() == calendar.execution.keys(), "universe windows")
    expected = {(signal, day, sid) for day, signal in calendar.owner.items() for sid in by_signal[signal]}
    coverage = index_rows(sources["coverage"], "coverage")
    events = index_rows(sources["events"], "events")
    closes = index_rows(sources["closes"], "closes")
    execution = index_rows(sources["execution"], "execution")
    require(expected == coverage.keys() == closes.keys(), "coverage and close keys")
    require(events.keys() <= expected, "event outside covered universe")
    require(execution.keys() == {k for k in expected if k[1] in calendar.next_closes}, "execution layout")
    require(all(row == closes[key] for key, row in execution.items()), "execution and close flags")

    coverage_counts = defaultdict(Counter)
    for key, row in coverage.items():
        observation = "REPORTED" if key in events else "NO_SOURCE_ROW"
        require((row["event_rows"], row["source_observation"]) == (str(int(key in events)), observation),
                ("coverage and event", key))
        coverage_counts[key[1]][observation] += 1
    coverage_rows = [dict(signal=calendar.owner[day], date=day, covered_keys=sum(coverage_counts[day].values()),
                          reported_events=coverage_counts[day]["REPORTED"],
                          no_source_rows=coverage_counts[day]["NO_SOURCE_ROW"],
                          no_source_row_entitlement_status=UNKNOWN)
                     for day in calendar.days]

    splits = index_rows(sources["splits"], "splits")
    require(splits.keys() == {k for k, r in events.items() if r["event_type"] == "splits"}, "splits projection keys")
    for key, row in splits.items():
        require(all(events[key][field] == value for field, value in row.items()), ("splits projection", key))
    off_grid = index_rows(sources["off_grid_events"], "off_grid_events")
    require(not (off_grid.keys() & expected), "off-grid event duplicates main grid")
    conditional_keys = {key_of(r) for r in sources["conditional"]}
    event_rows = []
    for key, event in sorted(events.items(), key=lambda entry: (entry[0][1], entry[0][2])):
        signal, day, sid = key
        close = closes[key]
        conflicts = [field for field in ("cash_failure", "basis_failure") if event[field].lower() != close[field]]
        payment = calendar.payment(day, event["scheduled_date"])
        event_rows.append(dict(signal=signal, date=day, security_id=sid, event_type=event["event_type"],
                               source_status=event["source_status"], usability=event["usability"],
                               cash_failure=event["cash_failure"], basis_failure=event["basis_failure"],
                               coverage="REPORTED", separate_split_projection=key in splits,
                               origin_on_signal=day in calendar.execution, origin_on_next_close=day in calendar.next_closes,
                               scheduled_date=event["scheduled_date"], scheduled_on_signal=event["scheduled_date"] in calendar.execution,
                               scheduled_on_next_close=event["scheduled_date"] in calendar.next_closes,
                               close_admissible=close["admissible"],
                               event_close_flag_status="STOP" if conflicts else "OK", conflicting_fields=" ".join(conflicts),
                               published_assumption="PLAN_CLOSE_3" if key in conditional_keys else "",
                               **payment, actual_payment=UNKNOWN, actual_spendability=UNKNOWN))
    return event_rows, coverage_rows, events, closes, execution, len(off_grid)


def conditional_rows(calendar, rows, events, closes, execution):
    conditions = index_rows(rows, "conditional")
    require(len(conditions) == 3, "conditional keys")
    output = []
    for key, row in sorted(conditions.items(), key=lambda entry: entry[0][1]):
        signal, day, sid = key
        event, close = events.get(key), closes.get(key)
        payment = calendar.payment(day, row["scheduled"])
        same_window = calendar.owner.get(day) == signal
        non_execution = day not in calendar.next_closes and key not in execution
        event_bound = bool(event and event["usability"] == "STOP" and event["event_type"] == "dividends"
                           and event["cash_failure"] == "True" and event["basis_failure"] == "False"
                           and not known(event["scheduled_date"]))
        price_bound = bool(close and close["admissible"] == UNKNOWN and close["cash_failure"] == "true"
                           and close["basis_failure"] == "false")
        if not same_window or not non_execution or row["scenario"] != "PLAN_CLOSE_3" or payment["plan_calendar_status"] == "STOP":
            status = "STOP"
        elif event is None or close is None or payment["plan_calendar_status"] == UNKNOWN:
            status = UNKNOWN
        else:
            status = "OK" if event_bound and price_bound else "STOP"
        output.append(dict(signal=signal, date=day, security_id=sid, scenario=row["scenario"],
                           event_source_status=event["usability"] if event else UNKNOWN,
                           price_source_status=close["admissible"] if close else UNKNOWN, same_window=same_window,
                           no_execution_key=non_execution, reported_event=event is not None, event_bound=event_bound,
                           price_bound=price_bound, date_dependency_status=status, scheduled=row["scheduled"], **payment,
                           actual_spendability=UNKNOWN, account_admission="NOT_GRANTED"))
    return output


def opening_check(actual, modeled, *, planned=None, strict=False):
    if not known(actual):
        return UNKNOWN if modeled is not None else "OUTSIDE_HORIZON"
    if not iso(actual) or (planned is not None and (actual < planned or (strict and actual == planned))):
        return "STOP"
    if modeled is None:
        return "OUTSIDE_HORIZON"
    return "OK" if actual == modeled else "STOP"


def settlement_rows(calendar, rows):
    sources = index_rows(rows, "settlements", lambda r: r["sale_date"])
    require(sources.keys() == calendar.rank.keys(), "settlement sale dates")
    output = []
    for day in calendar.days:
        row = sources[day]
        plan = row["settlement_t_plus_2"]
        on_after, strictly = (row[k] for k in ("first_open_on_or_after", "first_open_strictly_after"))
        exchange_pos = calendar.rank[day] + 2
        exchange_ref = calendar.days[exchange_pos] if exchange_pos < len(calendar.days) else None
        delta = None
        if not known(plan):
            proxy_status = UNKNOWN
            on_check = strict_check = UNKNOWN if exchange_ref is not None else "OUTSIDE_HORIZON"
            if known(on_after) or known(strictly):
                on_check = strict_check = "STOP"
        elif not iso(plan) or plan <= day:
            proxy_status = on_check = strict_check = "STOP"
        else:
            proxy_status = opening_check(plan, exchange_ref)
            if exchange_ref is not None:
                delta = (date.fromisoformat(plan) - date.fromisoformat(exchange_ref)).days
            on_check = opening_check(on_after, calendar.opening(plan), planned=plan)
            strict_check = opening_check(strictly, calendar.opening(plan, strict=True), planned=plan, strict=True)
        output.append(dict(sale_date=day, signal=calendar.owner[day], sale_on_signal=day in calendar.execution,
                           sale_on_next_close=day in calendar.next_closes, source_settlement_t_plus_2=plan,
                           exchange_second_session=exchange_ref, substitution_status=proxy_status,
                           plan_minus_exchange_calendar_days=delta, plan_on_signal=plan in calendar.execution,
                           plan_on_next_close=plan in calendar.next_closes, first_open_on_or_after=on_after,
                           first_open_strictly_after=strictly, on_or_after_calendar_status=on_check,
                           strictly_after_calendar_status=strict_check,
                           on_or_after_open_on_signal=on_after in calendar.execution,
                           on_or_after_open_on_next_close=on_after in calendar.next_closes,
                           strict_open_on_signal=strictly in calendar.execution,
                           strict_open_on_next_close=strictly in calendar.next_closes,
                           actual_cash_available=row["actual_cash_available"]))
    return output
