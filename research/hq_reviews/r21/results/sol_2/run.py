"""Дневной счет и состояние на двух сигналах R21 из датированных входов."""
import argparse
from collections import defaultdict
import csv
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[5]))
from research.hq_reviews.r21 import postings

ledger = postings.ledger
ORIGIN, PREFIX_END, END = ledger.ORIGIN, "2020-01-31", ledger.END
SIGNALS = (ORIGIN, PREFIX_END)
MARKS, CLOSES = "marks.csv", "closes.csv"
SIGNAL_HEADER = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSE_HEADER = ("date", "security_id", "close_usd", "status")
FILL_HEADER = (*ledger.TRADE_KEY, "archived_fill", "fill_price_usd")
COST_HEADER = (*ledger.TRADE_KEY, "commission_usd")
EVENT_HEADER = (*ledger.EVENT_KEY, "amount_usd")
STATE_HEADER = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
HOLDING_HEADER = ("model", "signal", "security_id", "held_shares", "mark_usd")
RIGHT_HEADER = ("model", "signal", "security_id", "origin", "amount_usd")


@dataclass
class Result:
    daily: list = field(default_factory=list)
    states: list = field(default_factory=list)
    holdings: list = field(default_factory=list)
    open_rights: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)

    def rejected(self, exc, model=None, day=None):
        detail = exc.detail.copy()
        if model is not None:
            detail["model"] = model
        if day is not None:
            detail["affected_date"] = day
        self.diagnostics.append(detail)


def require(ok, source, key, reason, status="STOP"):
    ledger.require(ok, source, key, reason, status)


def read_rows(directory, name, fields):
    line = 1
    try:
        with (directory / name).open(encoding="utf-8", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            require(tuple(next(reader, ())) == fields, name, {"row": line}, "unexpected_header")
            data = []
            for row in reader:
                line = reader.line_num
                require(len(row) == len(fields), name, {"row": line}, "wrong_number_of_fields")
                data.append(row)
            return data
    except FileNotFoundError as exc:
        raise ledger.Rejected("UNKNOWN", name, {}, "missing_input_file") from exc
    except (csv.Error, UnicodeError) as exc:
        raise ledger.Rejected("STOP", name, {"row": line}, "invalid_csv") from exc
    except OSError as exc:
        raise ledger.Rejected("STOP", name, {}, "input_read_failed") from exc


def iso(stamp, file, key):
    try:
        return date.fromisoformat(stamp).isoformat() == stamp
    except ValueError as exc:
        raise ledger.Rejected("STOP", file, key, "invalid_date") from exc


def read_window(directory):
    dates = sorted(k[0] for k in ledger.read_table(directory, ledger.CALENDAR, ("date",)))
    for day in dates:
        key = {"date": day}
        require(iso(day, ledger.CALENDAR, key) and ORIGIN <= day <= END, ledger.CALENDAR, key,
                "date_outside_window")
    for day in (*SIGNALS, ledger.EXECUTION[ORIGIN]):
        require(day in dates, ledger.CALENDAR, {"date": day}, "missing_required_session", "UNKNOWN")
    if dates[-1] == END:
        return ledger.read_calendar(directory)
    require(dates[-1] == PREFIX_END and len(dates) == 22, ledger.CALENDAR, {"last": dates[-1]},
            "incomplete_prefix_calendar", "UNKNOWN" if len(dates) < 22 else "STOP")
    require(dates[1] == ledger.EXECUTION[ORIGIN], ledger.CALENDAR, {"signal": ORIGIN, "execution": dates[1]},
            "execution_not_next_session")
    return dates


def select_input(directory, primary, substitute):
    names = [name for name in (primary, substitute) if (directory / name).exists()]
    require(len(names) <= 1, primary, {}, "conflicting_input_names")
    return names[0] if names else primary


def grouped_book(directory, name, fields, date_field, dates, result, blocked_from, payments_between_sessions=False):
    data = defaultdict(list)
    slot = fields.index(date_field)
    for row in read_rows(directory, name, fields):
        book, day = row[0], row[slot]
        key_width = len(ledger.EVENT_KEY if date_field == "date" else ledger.TRADE_KEY)
        key = dict(zip(fields[:key_width], row))
        within = day in dates or (payments_between_sessions and ORIGIN < day <= dates[-1])
        canonical = False
        known_book = book in ledger.BOOKS
        try:
            canonical = iso(day, name, key)
            require(known_book, name, key, "unknown_book", "UNKNOWN" if book in ("", "UNKNOWN") else "STOP")
            require(canonical and within, name, key, "row_outside_calendar")
        except ledger.Rejected as exc:
            result.rejected(exc, book if known_book else None, day)
            earliest = max(day, ORIGIN) if canonical else ORIGIN
            for affected in ((book,) if known_book else ledger.BOOKS):
                blocked_from[affected] = min(blocked_from.get(affected, earliest), earliest)
            continue
        data[book, day].append(row)
    return data


def grouped_market(directory, name, fields, dates, result):
    index = defaultdict(dict)
    duplicates = defaultdict(set)
    for day, sid, *values in read_rows(directory, name, fields):
        key = {fields[0]: day, "security_id": sid}
        try:
            require(iso(day, name, key) and day in dates, name, key, "quote_outside_calendar")
            require(sid and sid != "UNKNOWN", name, key, "missing_security_id", "UNKNOWN")
            require(sid == sid.strip(), name, key, "invalid_security_id")
            require(sid not in index[day], name, key, "duplicate_key")
        except ledger.Rejected as exc:
            result.rejected(exc, day=day)
            if day in dates and sid in index[day]:
                duplicates[day].add(sid)
            continue
        index[day][sid] = values
    return index, duplicates


def write_csv(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def trades_for(projection, fills, costs, book, day):
    if not (fills or costs):
        return ()
    write_csv(projection / ledger.FILLS, FILL_HEADER, fills)
    write_csv(projection / ledger.COST, COST_HEADER, costs)
    return ledger.index_trades(projection).get((book, day), ())


def events_for(projection, rows, dates, book, day):
    if not rows:
        return {}
    write_csv(projection / ledger.EVENTS, EVENT_HEADER, rows)
    return postings.events(projection, dates).get((book, day), {})


def accrue(account, events):
    for event in events:
        key, right, raw = event
        amount = ledger.exact(raw, ledger.EVENTS, key, "amount_usd")
        if amount == 0:
            # Как в postings.py, явный ноль сохраняет ключ до выплаты
            account.claims[right] = ledger.ZERO
        else:
            account.accrue([event])


def dated_equity(account, book, day, prices, duplicates):
    selected = {}
    for sid in account.held:
        key = {"book": book, "date": day, "security_id": sid}
        require(sid not in duplicates, CLOSES, key, "duplicate_key")
        if sid in prices:
            quote, status = prices[sid]
            require(status == "conditional_nominal_vendor_close", CLOSES, key, "unconfirmed_dated_close",
                    "UNKNOWN")
            selected[sid] = quote
    try:
        return account.close(book, day, selected)
    except ledger.Rejected as exc:
        if exc.detail["source"] == ledger.MARKS:
            exc.detail["source"] = CLOSES
        raise


def snapshot(account, daily, marks, duplicates):
    book, signal, settled, unsettled, rights, equity, nav = daily
    key = {"model": book, "signal": signal}
    require(not duplicates, MARKS, {**key, "security_id": min(duplicates, default="")}, "ambiguous_signal_quotes")
    active = set()
    for sid, (flag, timestamp, execution, _) in marks.items():
        item = {**key, "security_id": sid}
        require(flag in ("0", "1"), MARKS, item, "unconfirmed_active_flag",
                "UNKNOWN" if flag in ("", "UNKNOWN") else "STOP")
        require(timestamp not in ("", "UNKNOWN") and execution not in ("", "UNKNOWN"), MARKS, item,
                "missing_signal_time_or_next_session", "UNKNOWN")
        try:
            instant = datetime.fromisoformat(timestamp)
        except ValueError as exc:
            raise ledger.Rejected("STOP", MARKS, item, "invalid_signal_timestamp") from exc
        want = datetime.fromisoformat(f"{signal}T23:00:00+00:00")
        require(instant.utcoffset() == timedelta(0) and instant == want and execution == ledger.EXECUTION[signal],
                MARKS, item, "signal_time_or_next_session_mismatch")
        if flag == "1":
            active.add(sid)
    require(len(active) == 16, MARKS, key, "incomplete_active_universe", "UNKNOWN" if len(active) < 16 else "STOP")
    holdings, signal_value = [], ledger.ZERO
    for sid in sorted(active | account.held.keys()):
        item = {**key, "security_id": sid}
        require(sid in marks, MARKS, item, "missing_signal_mark_for_held_exit", "UNKNOWN")
        price = ledger.exact(marks[sid][-1], MARKS, item, "mark_usd")
        require(price > 0, MARKS, item, "nonpositive_signal_mark")
        units = account.held.get(sid, 0)
        holdings.append((book, signal, sid, units, ledger.amount_text(price)))
        signal_value += units * price
    require(signal_value == equity, MARKS, key, "signal_equity_differs_from_dated_close")
    state = (book, signal, *(ledger.amount_text(v) for v in (nav, settled, unsettled, rights)))
    claims = [(book, signal, sid, origin, ledger.amount_text(amount))
              for (sid, origin), amount in sorted(account.claims.items())]
    return state, holdings, claims


def replay(directory, dates):
    result = Result()
    fill_name = select_input(directory, ledger.FILLS, "fills.csv")
    event_name = select_input(directory, "all_events.csv", "events.csv")
    blocked_from = {}
    fills = grouped_book(directory, fill_name, FILL_HEADER, "execution", dates, result, blocked_from)
    costs = grouped_book(directory, ledger.COST, COST_HEADER, "execution", dates, result, blocked_from)
    events = grouped_book(directory, event_name, EVENT_HEADER, "date", dates, result, blocked_from,
                          payments_between_sessions=True)
    signals, signal_conflicts = grouped_market(directory, MARKS, SIGNAL_HEADER, SIGNALS, result)
    closes, close_conflicts = grouped_market(directory, CLOSES, CLOSE_HEADER, dates[1:], result)
    accounts = {book: ledger.Account() for book in ledger.BOOKS}
    stopped = set()
    timeline = sorted(set(dates) | {day for _, day in events})
    with tempfile.TemporaryDirectory() as work:
        projection = Path(work)
        for day in timeline:
            for book, account in accounts.items():
                if book in stopped or (book in blocked_from and day >= blocked_from[book]):
                    continue
                key = book, day
                try:
                    flow = events_for(projection, events.get(key, ()), dates, book, day)
                    accrue(account, flow.get(ledger.ENTITLEMENT, ()))
                    if day in dates:
                        account.execute(trades_for(projection, fills.get(key, ()), costs.get(key, ()), book, day))
                    account.pay(flow.get(ledger.PAYMENT, ()))
                    if day not in dates:
                        continue
                    daily = dated_equity(account, book, day, closes.get(day, {}), close_conflicts.get(day, ()))
                except ledger.Rejected as exc:
                    exc.detail["source"] = {ledger.FILLS: fill_name, ledger.EVENTS: event_name}.get(
                        exc.detail["source"], exc.detail["source"])
                    result.rejected(exc, book, day)
                    stopped.add(book)
                    continue
                result.daily.append(daily)
                if day in SIGNALS:
                    try:
                        state, holdings, rights = snapshot(account, daily, signals.get(day, {}),
                                                            signal_conflicts.get(day, ()))
                    except ledger.Rejected as exc:
                        result.rejected(exc, book, day)
                        continue
                    result.states.append(state)
                    result.holdings.extend(holdings)
                    result.open_rights.extend(rights)
    return result


def reconstruct_prefix(directory, dates=None):
    """Получить состояние до 31.01 на реально укороченной папке входов."""
    dates = read_window(directory) if dates is None else dates
    require(dates[-1] == PREFIX_END and len(dates) == 22, ledger.CALENDAR, {"last": dates[-1]},
            "prefix_requires_physical_cut")
    return replay(directory, dates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        args.output.mkdir(parents=True)
    except OSError:
        return ledger.report_rejection({"status": "STOP", "source": "output", "key": {},
                                        "reason": "new_output_directory_required"})
    try:
        dates = read_window(args.input)
        result = reconstruct_prefix(args.input, dates) if dates[-1] == PREFIX_END else replay(args.input, dates)
    except ledger.Rejected as exc:
        return ledger.report_rejection(exc.detail, args.output)
    try:
        ledger.write_output(args.output, result.daily)
        write_csv(args.output / "state.csv", STATE_HEADER, result.states)
        write_csv(args.output / "holdings.csv", HOLDING_HEADER, result.holdings)
        write_csv(args.output / "open_rights.csv", RIGHT_HEADER, result.open_rights)
        if result.diagnostics:
            record = {"status": "STOP" if any(r["status"] == "STOP" for r in result.diagnostics) else "UNKNOWN",
                      "rows_retained": {"daily": len(result.daily), "state": len(result.states),
                                        "holdings": len(result.holdings)}, "diagnostics": result.diagnostics}
            line = json.dumps(record, ensure_ascii=False)
            (args.output / "diagnostic.json").write_text(line + "\n", encoding="utf-8")
            print(line, file=sys.stderr)
            return 1
    except OSError:
        return ledger.report_rejection({"status": "STOP", "source": "output", "key": {},
                                        "reason": "output_write_failed"}, args.output)
    print(f"PASS R21 Sol 2 daily={len(result.daily)} state={len(result.states)} holdings={len(result.holdings)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
