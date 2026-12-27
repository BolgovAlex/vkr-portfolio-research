"""Датированные поля разработки и календарь условной выручки R82."""

import csv
from bisect import bisect_left
from collections import Counter
from pathlib import Path

from adapter import CENT_MICRO, FEE_BP, OUTSIDE, calendar_index, iso_day, sale_timeline


YEARS = ("2019", "2021")
HUB = Path("research/hq_reviews")
NO_DECISION = "NO_DECISION"
UNKNOWN = "UNKNOWN"
VALID_PRICE = "CONDITIONAL"
RANKS = set(range(1, 17))
ACCESS_LABELS = (NO_DECISION, UNKNOWN, OUTSIDE, "YES", "NO")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def window_index(scope, schedule):
    """Связь сигнала, первой сессии и последнего дня окна."""
    rows = [row for row in schedule if row["year"] == scope["year"]]
    signals = scope["signals"]
    trading = scope["trading"]
    if tuple(row["signal"] for row in rows) != signals:
        raise ValueError(f"Год {scope['year']}: календарь и расписание сигналов расходятся")
    for number, row in enumerate(rows, 1):
        signal = row["signal"]
        first = trading[bisect_left(trading, signal) + 1]
        end = signals[number] if number < len(signals) else trading[-1]
        if (row["slot"], row["next_session"], row["end"]) != (str(number), first, end):
            raise ValueError(f"Неправильные границы окна {signal}")
    return {row["signal"]: row for row in rows}


def _quote(row, ordinal, daily):
    if row is None:
        return {
            "ordinal": ordinal, "status": UNKNOWN, "reason": "MISSING_ROW",
            "cents": None, "rows": 0, "event_rows": None,
        }
    rank = int(row["ordinal"]) if row["ordinal"] else None
    status = row["status"]
    if rank != ordinal or status not in (VALID_PRICE, UNKNOWN, "STOP"):
        raise ValueError(f"Порядок или статус цены не подтвержден: {row}")
    cents = int(row["cents"]) if row["cents"] else None
    source_rows = int(row["rows"])
    event_rows = int(row["event_rows"]) if daily and row["event_rows"] else None
    if status == VALID_PRICE:
        if cents is None or cents <= 0 or source_rows != 1:
            raise ValueError(f"Неподтвержденная условная цена: {row}")
    elif cents is not None:
        raise ValueError(f"Заполнена цена при отказе или пропуске: {row}")
    if source_rows < 0 or (event_rows is not None and event_rows < 0):
        raise ValueError(f"Отрицательный счетчик строк: {row}")
    return {
        "ordinal": rank, "status": status, "reason": row["reason"], "cents": cents,
        "rows": source_rows, "event_rows": event_rows,
    }


def _index_quotes(rows):
    by_security = {}
    for row in rows:
        key = row["security_id"]
        if not key or key in by_security:
            raise ValueError(f"Повторный или пустой код в ценовом срезе: {row}")
        by_security[key] = row
    return by_security


def signal_slice(scope, windows, marks, day):
    """Отметки одного сигнала в порядке состава и прежних выпусков."""
    year = scope["year"]
    window = windows[day]
    today = _index_quotes(row for row in marks if row["year"] == year and row["signal"] == day)
    ranked = sorted((int(row["ordinal"]), code) for code, row in today.items() if row["ordinal"])
    if {rank for rank, _ in ranked} != RANKS or len(ranked) != len(RANKS):
        raise ValueError(f"Состав сигнала {day} не восстанавливается из отметок")
    ranks = {code: rank for rank, code in ranked}
    previous = {
        row["security_id"] for row in marks
        if row["year"] == year and row["ordinal"] and row["signal"] < day and row["signal"] in windows
    }
    active = tuple(ranks)
    cumulative = active + tuple(sorted(previous - ranks.keys()))
    return {
        "year": year,
        "signal": day,
        "next_session": window["next_session"],
        "active": active,
        "cumulative": cumulative,
        "raw_keys": len(today),
        "quotes": {code: _quote(today.get(code), ranks.get(code), daily=False) for code in cumulative},
    }


def close_slice(scope, windows, marks, closes, day):
    """Закрытия одной сессии по последнему сигналу строго до нее."""
    if day not in scope["trading"] or day == scope["first_day"]:
        raise ValueError(f"Вне календаря переходов: {day}")
    signals = scope["signals"]
    signal_index = bisect_left(signals, day) - 1
    signal = signals[signal_index]
    next_signal = signals[signal_index + 1] if signal_index + 1 < len(signals) else NO_DECISION
    mark_slice = signal_slice(scope, windows, marks, signal)
    year = scope["year"]
    today = _index_quotes(row for row in closes if row["year"] == year and row["date"] == day)
    if any(row["signal"] != signal for row in today.values()):
        raise ValueError(f"Ключ окна дневной строки расходится с календарем: {day}")
    active = mark_slice["active"]
    cumulative = mark_slice["cumulative"]
    return {
        "year": year,
        "signal": signal,
        "date": day,
        "next_signal": next_signal,
        "first_close": day == windows[signal]["next_session"],
        "active": active,
        "cumulative": cumulative,
        "raw_keys": len(today),
        "quotes": {
            code: _quote(today.get(code), mark_slice["quotes"][code]["ordinal"], daily=True)
            for code in cumulative
        },
    }


def access_status(next_signal, available):
    if next_signal == NO_DECISION:
        return NO_DECISION
    if available in (UNKNOWN, OUTSIDE):
        return available
    return "YES" if available <= next_signal else "NO"


def one_share_net(cents):
    return None if cents is None else cents * (CENT_MICRO - FEE_BP)


def _missing(quotes, group):
    return {code for code in group if quotes[code]["cents"] is None}


def _gap(phase, report, code, last_available):
    day = report["date"] if phase == "CLOSE" else report["signal"]
    quote = report["quotes"][code]
    active = code in report["active"]
    due_order = phase == "SIGNAL" or report["first_close"]
    previous = last_available.get(code)
    return {
        "year": report["year"], "phase": phase, "signal": report["signal"], "date": day,
        "security_id": code, "active": int(active), "first_close": int(phase == "CLOSE" and due_order),
        "status": quote["status"], "reason": quote["reason"], "source_rows": quote["rows"],
        "event_rows": quote["event_rows"],
        "mark_when": "INCOMING_SHARES_GT_0",
        "buy_limit_when": "TARGET_GT_INCOMING" if phase == "SIGNAL" and active else "",
        "sell_limit_when": (
            ("TARGET_LT_INCOMING" if active else "MANDATORY_EXIT_IF_HELD") if phase == "SIGNAL" else ""
        ),
        "execution_when": (
            ("NONZERO_ORDER" if active else "MANDATORY_EXIT_IF_HELD") if phase == "CLOSE" and due_order else ""
        ),
        "previous_available": previous[0] if previous else None,
        "previous_phase": previous[1] if previous else None,
        "calendar_days_since_available": (iso_day(day) - iso_day(previous[0])).days if previous else None,
    }


def _counts(counter, labels=ACCESS_LABELS):
    return {label: counter[label] for label in labels}


def _update_statistic(states, timeline, available, naive, next_signal, day, known_net):
    actual_access = access_status(next_signal, available)
    settled_access = access_status(next_signal, timeline["settlement_date"])
    states["days_by_access"][actual_access] += 1
    states["settlement_days_by_access"][settled_access] += 1
    states["known_net_keys_by_access"][actual_access] += known_net
    states["known_net_keys_by_settlement_access"][settled_access] += known_net
    if settled_access == "YES" and actual_access == "NO":
        states["settlement_yes_availability_no_dates"].append(day)
    if available != naive:
        states["different_from_three_trading_days"].append(day)
    if timeline["settlement_date"] != OUTSIDE:
        states["settlement_inside_year_days"] += 1
    if available != OUTSIDE:
        states["access_inside_year_days"] += 1
        states["elapsed_calendar_days"][timeline["elapsed_days"]] += 1
        states["elapsed_trading_sessions"][timeline["elapsed_sessions"]] += 1
    return actual_access, settled_access


def _year_tables(scope, windows, marks, closes, tables):
    trading = scope["trading"]
    last_available = {}
    marks_at = {}
    states = {
        "days_by_access": Counter(), "settlement_days_by_access": Counter(),
        "known_net_keys_by_access": Counter(), "known_net_keys_by_settlement_access": Counter(),
        "elapsed_calendar_days": Counter(),
        "elapsed_trading_sessions": Counter(), "settlement_yes_availability_no_dates": [],
        "different_from_three_trading_days": [], "settlement_inside_year_days": 0,
        "access_inside_year_days": 0,
        "discrepant_calendar_dates": [
            day for day in scope["days"]
            if scope["by_day"][day]["trading"] != scope["by_day"][day]["settlement"]
        ],
    }
    counts = Counter()
    for i, day in enumerate(trading):
        reports = []
        if i:
            daily = close_slice(scope, windows, marks, closes, day)
            reports.append(("CLOSE", daily))
            quotes, active, cumulative = daily["quotes"], daily["active"], daily["cumulative"]
            missing_active = _missing(quotes, active)
            missing_all = _missing(quotes, cumulative)
            first_close = daily["first_close"]
            signal = daily["signal"]
            next_signal = daily["next_signal"]
            timeline = sale_timeline(scope, day)
            settled, available = timeline["settlement_date"], timeline["release"]
            naive = trading[i + 3] if i + 3 < len(trading) else OUTSIDE
            known_net = len(active) - len(missing_active)
            access, access_at_t2 = _update_statistic(states, timeline, available, naive, next_signal, day, known_net)
            counts.update({
                "sessions": 1, "raw_close_keys": daily["raw_keys"],
                "active_close_keys": len(active), "cumulative_close_keys": len(cumulative),
                "unknown_active_close_keys": len(missing_active),
                "unknown_cumulative_close_keys": len(missing_all),
                "incomplete_active_close_days": int(bool(missing_active)),
                "incomplete_cumulative_close_days": int(bool(missing_all)),
                "unknown_active_first_close_keys": len(missing_active) if first_close else 0,
                "unknown_cumulative_first_close_keys": len(missing_all) if first_close else 0,
                "known_net_keys": known_net, "all_net_known_days": int(known_net == len(active)),
                "any_net_known_days": int(known_net > 0),
                "all_net_known_and_yes_days": int(access == "YES" and known_net == len(active)),
                "any_net_known_and_yes_days": int(access == "YES" and known_net > 0),
            })
            tables["coverage.csv"].append({
                "year": scope["year"], "signal": signal, "date": day, "next_signal": next_signal,
                "first_close": int(first_close), "active": len(active), "cumulative": len(cumulative),
                "raw_keys": daily["raw_keys"], "missing_active": len(missing_active),
                "missing_cumulative": len(missing_all), "access": access,
            })
            if first_close:
                active_marks, all_marks = marks_at[signal]
                tables["first_close.csv"].append({
                    "year": scope["year"], "signal": signal, "date": day,
                    "replaced": windows[signal]["replaced"], "active": len(active), "cumulative": len(cumulative),
                    "missing_signal_active": len(active_marks), "missing_close_active": len(missing_active),
                    "missing_signal_cumulative": len(all_marks), "missing_close_cumulative": len(missing_all),
                    "missing_both_cumulative": len(all_marks & missing_all),
                })
            for code in active:
                quote = quotes[code]
                cents = quote["cents"]
                tables["access.csv"].append({
                    "year": scope["year"], "signal": signal, "date": day, "security_id": code,
                    "next_signal": next_signal, "settlement": settled, "available": available,
                    "access": access, "net_micro": one_share_net(cents),
                    "close_usd": None if cents is None else f"{cents // 100}.{cents % 100:02d}",
                    "price_status": quote["status"], "price_reason": quote["reason"],
                    "event_rows": quote["event_rows"], "access_at_settlement": access_at_t2,
                    "third_trading_date": naive, "elapsed_calendar_days": timeline["elapsed_days"],
                    "elapsed_trading_sessions": timeline["elapsed_sessions"],
                })
        if day in windows:
            snapshot = signal_slice(scope, windows, marks, day)
            reports.append(("SIGNAL", snapshot))
            missing_active = _missing(snapshot["quotes"], snapshot["active"])
            missing_all = _missing(snapshot["quotes"], snapshot["cumulative"])
            marks_at[day] = (missing_active, missing_all)
            counts.update({
                "signals": 1, "raw_mark_keys": snapshot["raw_keys"],
                "active_mark_keys": len(snapshot["active"]), "cumulative_mark_keys": len(snapshot["cumulative"]),
                "unknown_active_mark_keys": len(missing_active), "unknown_cumulative_mark_keys": len(missing_all),
                "incomplete_mark_days": int(bool(missing_all)),
            })
        for phase, report in reports:
            for code, quote in report["quotes"].items():
                if quote["cents"] is None:
                    tables["gaps.csv"].append(_gap(phase, report, code, last_available))
                else:
                    last_available[code] = (day, phase)

    for label in (
        "days_by_access", "settlement_days_by_access", "known_net_keys_by_access",
        "known_net_keys_by_settlement_access",
    ):
        states[label] = _counts(states[label])
    for label in ("elapsed_calendar_days", "elapsed_trading_sessions"):
        states[label] = {str(key): value for key, value in sorted(states[label].items())}
    return dict(counts) | states


def write_static(root, out):
    """Записать статические таблицы и вернуть сводку без состояний счета."""
    hub = root / HUB
    shared = hub / "r82" / "shared"
    calendar = read_csv(shared / "calendar.csv")
    marks = read_csv(shared / "marks.csv")
    schedule = read_csv(shared / "schedule.csv")
    tables = {name: [] for name in ("access.csv", "coverage.csv", "first_close.csv", "gaps.csv")}
    starts = {}
    for year in YEARS:
        scope = calendar_index(year, [row for row in calendar if row["year"] == year])
        windows = window_index(scope, schedule)
        closes = read_csv(hub / "r80" / "panel" / f"closes_{year}.csv")
        starts[year] = _year_tables(scope, windows, marks, closes, tables)
    for name, rows in tables.items():
        write_csv(out / name, rows)
    example = next(
        row for row in tables["access.csv"]
        if row["year"] == "2021" and row["date"] == "2021-05-26" and row["net_micro"] is not None
    )
    return {"starts": starts, "files": {name: len(rows) for name, rows in tables.items()}, "example": example}
