"""Пакеты S04 в условной базе каждого сигнала"""

import argparse
import csv
import json
import sys
from collections import Counter
from itertools import pairwise
from pathlib import Path

if __name__ == "__main__":
    sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[3])]

from api import audit_pair, link

REV = "0ae60260b9727747c706cb16691db4ab6fca12e6"
INCLUDE = ("nominal", "funds")
TARGET_PCT = 80
ISSUE_CAP_PCT = 10
MIN_ISSUES = (TARGET_PCT + ISSUE_CAP_PCT - 1) // ISSUE_CAP_PCT
DECISIONS = 300

STAGES = ("members", "unique_cusip", "scheduled", "priced", "priced_with_event_state")
EVENT_FIELDS = {
    "no_recorded_event": "event_no_record",
    "cash_amount_and_payable_supported": "event_cash_supported",
    "quantity_split_with_document": "event_split_supported",
    "unresolved_cash_amount_or_payment": "event_cash_unresolved",
    "unresolved_basis_distribution_or_multiple_actions": "event_basis_unresolved",
}
GAPS = ("gap_exit", "gap_unknown_cusip", "gap_changed_cusip", "gap_no_assignment", "gap_no_price")
MONTH_FIELDS = (
    "signal", "session", "month_end", *STAGES, "nominal_entries", "unmatched_entries",
    "scheduled_unknown_price", *EVENT_FIELDS.values(), "event_other_or_unknown",
    "previous_priced", "continued_priced", *GAPS,
)
POINT_FIELDS = (
    "signal", "session", "ticker", "in_index", "cusip_known", "scheduled",
    "price_known", "event", "reason",
)
UNMATCHED_REASONS = ("OUTSIDE_START", "LABEL_CHANGE", "UNPROVEN_LINK", "OFF_PHASE")
UNMATCHED_FIELDS = (
    "signal", "reason", "entries", "conditional_price", "end_label_same", "end_label_changed",
    "end_label_unknown",
)


def _known_event(state):
    return isinstance(state, str) and bool(state.strip()) and state != "UNKNOWN"


def _month(result, unmatched):
    scheduled = [row for row in result.values() if row["scheduled"]]
    priced = [row for row in scheduled if row["price"] is not None]
    events = Counter(
        EVENT_FIELDS.get(row["event"], "event_other_or_unknown")
        if _known_event(row["event"]) else "event_other_or_unknown"
        for row in scheduled
    )
    return {
        "members": len(result),
        "unique_cusip": sum(row["security_id"] is not None for row in result.values()),
        "scheduled": len(scheduled),
        "priced": len(priced),
        "priced_with_event_state": sum(_known_event(row["event"]) for row in priced),
        "nominal_entries": len(scheduled) + len(unmatched),
        "unmatched_entries": len(unmatched),
        "scheduled_unknown_price": len(scheduled) - len(priced),
        **{field: events[field] for field in EVENT_FIELDS.values()},
        "event_other_or_unknown": events["event_other_or_unknown"],
    }


def _gaps(previous_priced, current):
    counts = dict.fromkeys(("continued_priced", *GAPS), 0)
    for ticker, identifier in previous_priced.items():
        row = current.get(ticker)
        if row is None:
            reason = "gap_exit"
        elif row["security_id"] is None:
            reason = "gap_unknown_cusip"
        elif row["security_id"] != identifier:
            reason = "gap_changed_cusip"
        elif not row["scheduled"]:
            reason = "gap_no_assignment"
        elif row["price"] is None:
            reason = "gap_no_price"
        else:
            reason = "continued_priced"
        counts[reason] += 1
    return {"previous_priced": len(previous_priced), **counts}


def _unmatched_groups(signal, rows):
    groups = []
    for reason in UNMATCHED_REASONS:
        subset = [row for row in rows.values() if row["reason"] == reason]
        if subset:
            groups.append({
                "signal": signal,
                "reason": reason,
                "entries": len(subset),
                "conditional_price": sum(row["conditional_price"] for row in subset),
                "end_label_same": sum(row["end_label_state"] == "SAME" for row in subset),
                "end_label_changed": sum(row["end_label_state"] == "CHANGED" for row in subset),
                "end_label_unknown": sum(row["end_label_state"] == "UNKNOWN" for row in subset),
            })
    return groups


def _point(signal, session, ticker, result):
    row = result.get(ticker)
    return {
        "signal": signal,
        "session": session,
        "ticker": ticker,
        "in_index": row is not None,
        "cusip_known": row is not None and row["security_id"] is not None,
        "scheduled": row is not None and row["scheduled"],
        "price_known": row is not None and row["price"] is not None,
        "event": row["event"] if row is not None else None,
        "reason": row["reason"] if row is not None else "OUTSIDE_START",
    }


def _screen(months, column):
    qualifying = [row for row in months if row[column] >= MIN_ISSUES]
    first = qualifying[0] if qualifying else None
    return {
        "dates": len(qualifying),
        "first_signal": first["signal"] if first else "UNKNOWN",
        "first_session": first["session"] if first else "UNKNOWN",
        "first_count": first[column] if first else None,
    }


def _summary(months, unmatched):
    totals = {
        field: sum(row[field] for row in months)
        for field in MONTH_FIELDS[3:]
    }
    gaps = {}
    for cause in GAPS:
        affected = [row["signal"] for row in months if row[cause]]
        gaps[cause] = {
            "rows": totals[cause],
            "dates": len(affected),
            "first_signal": affected[0] if affected else "UNKNOWN",
            "last_signal": affected[-1] if affected else "UNKNOWN",
        }
    waiting = [row["signal"] for row in months if row["unique_cusip"] >= MIN_ISSUES and not row["scheduled"]]
    return {
        "source_sha": REV,
        "scope": "DATED_S03_INDEX_AND_CONDITIONAL_S04",
        "status": "OK",
        "wide_universe": "STOP",
        "submission": "STOP",
        "strict_availability": "UNKNOWN",
        "trading_status": "UNKNOWN",
        "decision_dates": len(months),
        "target_pct": TARGET_PCT,
        "issue_cap_pct": ISSUE_CAP_PCT,
        "minimum_issues": MIN_ISSUES,
        "first_decision": months[0],
        "last_decision": months[-1],
        "screen": {column: _screen(months, column) for column in STAGES},
        "no_schedule_despite_eight_keys": {
            "dates": len(waiting),
            "first_signal": waiting[0] if waiting else "UNKNOWN",
            "last_signal": waiting[-1] if waiting else "UNKNOWN",
        },
        "totals": totals,
        "unmatched_by_reason": {
            reason: sum(row["entries"] for row in unmatched if row["reason"] == reason)
            for reason in UNMATCHED_REASONS
        },
        "unmatched_end_label_states": {
            field: sum(row[field] for row in unmatched)
            for field in ("end_label_same", "end_label_changed", "end_label_unknown")
        },
        "outside_with_conditional_price": sum(
            row["conditional_price"] for row in unmatched if row["reason"] == "OUTSIDE_START"
        ),
        "gaps_among_previous_priced_keys": gaps,
    }


def analyze(feed, root):
    calendar = [day for day in feed.dates(feed.END) if day >= feed.FIRST]
    if len(calendar) != DECISIONS + 1 or calendar[-2] != feed.LAST or calendar[-1] != feed.END:
        raise ValueError("Нужны 300 соседних пар для сигналов R127")

    months = []
    unmatched = []
    examples = []
    prior_priced = {}
    first_priced_ibm = None
    frames = feed.frames(feed.END, root, include=INCLUDE, first=feed.FIRST)
    for dates, (previous, current) in zip(pairwise(calendar), pairwise(frames), strict=True):
        signal, end = dates
        if (previous["day"], current["day"]) != dates:
            raise ValueError(f"{signal}: кадры расходятся с календарем")
        result, unlinked = audit_pair(previous, current)
        session = current["span"][1]
        months.append({
            "signal": signal,
            "session": session,
            "month_end": end,
            **_month(result, unlinked),
            **_gaps(prior_priced, result),
        })
        unmatched.extend(_unmatched_groups(signal, unlinked))
        if signal == feed.FIRST:
            examples.extend(_point(signal, session, ticker, result) for ticker in ("IBM", "TEN-202211"))
        candidate = _point(signal, session, "IBM", result)
        if first_priced_ibm is None and candidate["price_known"]:
            first_priced_ibm = candidate
            examples.append(candidate)
        if signal == feed.LAST:
            examples.append(candidate)
        prior_priced = {ticker: row["security_id"] for ticker, row in result.items() if row["price"] is not None}
    return _summary(months, unmatched), months, unmatched, examples


def query(feed, root, signal, issue=None, ticker=None):
    """Статусы одной строки без экспорта ключа или численного номинала"""
    if bool(issue) == bool(ticker):
        raise ValueError("Нужен один точный security_id или одна метка")
    calendar = feed.dates(feed.END)
    if signal not in calendar or not feed.FIRST <= signal <= feed.LAST:
        raise ValueError("Сигнал должен быть одним из 300 закрытий R127")
    end = calendar[calendar.index(signal) + 1]
    previous, current = feed.frames(end, root, include=INCLUDE, first=signal)
    session = current["span"][1]
    if ticker is not None:
        return {**_point(signal, session, ticker, link(previous, current)), "trading_status": "UNKNOWN"}

    linked, unmatched = audit_pair(previous, current)
    ticker = next((name for name, row in linked.items() if row["security_id"] == issue), None)
    if ticker is not None:
        return {**_point(signal, session, ticker, linked), "trading_status": "UNKNOWN"}
    entry = unmatched.get((signal, issue, session))
    return {
        "signal": signal, "session": session, "ticker": None, "in_index": None,
        "cusip_known": False, "scheduled": entry is not None, "price_known": False, "event": None,
        "unmatched_conditional_record": entry["conditional_price"] if entry is not None else False,
        "end_label_state": entry["end_label_state"] if entry is not None else None,
        "reason": entry["reason"] if entry is not None else "NO_START_LINK",
        "trading_status": "UNKNOWN",
    }


def _n(value):
    return f"{value:,}".replace(",", " ")


def _section(summary, examples):
    stages = {
        "members": "Метки в составе", "unique_cusip": "Однозначный CUSIP",
        "scheduled": "Назначение", "priced": "Условная оценка",
        "priced_with_event_state": "Оценка и записанный статус события",
    }
    screen_rows = "\n".join(
        f"| {stages[stage]} | {stats['dates']} | {stats['first_signal']} | {stats['first_session']} | "
        f"{stats['first_count'] if stats['first_count'] is not None else 'UNKNOWN'} |"
        for stage, stats in summary["screen"].items()
    )
    cases = "\n".join(
        f"| {row['signal']} | {row['session']} | {row['ticker']} | {row['reason']} | "
        f"{row['event'] or 'UNKNOWN'} |"
        for row in examples
    )
    total = summary["totals"]
    unmatched = summary["unmatched_by_reason"]
    end_states = summary["unmatched_end_label_states"]
    no_schedule = summary["no_schedule_despite_eight_keys"]
    gap_sum = sum(total[cause] for cause in GAPS)
    return f"""# Назначение S04 и необходимое число выпусков

На каждом из {summary['decision_dates']} сигналов список меток и однозначный кандидат CUSIP берутся из состава на закрытии сигнала. Запись назначения присоединяется по точному совпадению сигнала, выпуска и первой следующей сессии XNYS. Для условного номинала нужны положительное конечное значение и допущенный статус котировки. Статус события хранится отдельно. Дата первой сессии здесь обозначает день оценки из месячного блока, ее историческая доступность на этот момент остается UNKNOWN

Всего в потоке {_n(total['nominal_entries'])} назначений. Связано {_n(total['scheduled'])}, условный номинал пригоден у {_n(total['priced'])}. У {total['scheduled_unknown_price']} связанных назначений цена остается UNKNOWN. У {total['event_cash_unresolved']} связанных записей сохранен нерешенный вопрос суммы или даты денежного события. Статус отсутствия зарегистрированного события относится к имеющемуся регистру

Из {total['unmatched_entries']} записей вне связи {unmatched['OUTSIDE_START']} имеют однозначную метку в funds, отсутствующую в составе на сигнале. Случаев смены метки {unmatched['LABEL_CHANGE']}, отсутствия доказательства исходной связи {unmatched['UNPROVEN_LINK']}, назначения вне заданной фазы {unmatched['OFF_PHASE']}. На правом крае {end_states['end_label_same']} записей сохраняют ту же метку, у {end_states['end_label_unknown']} соответствие UNKNOWN. Если убрать только ограничение состава, дополнительно стали бы адресуемы {unmatched['OUTSIDE_START']} назначений, из них {summary['outside_with_conditional_price']} с условной ценой

При выборе доли вложений {TARGET_PCT}% и потолке {ISSUE_CAP_PCT}% на выпуск нужно не меньше {MIN_ISSUES} разных выпусков. Таблица показывает прохождение только этого необходимого условия

| Стадия | Дат с 8 и более | Первый сигнал | Первая сессия | Число на первом сигнале |
| --- | ---: | --- | --- | ---: |
{screen_rows}

На {no_schedule['dates']} датах с {no_schedule['first_signal']} по {no_schedule['last_signal']} было не меньше восьми кандидатов CUSIP при отсутствии назначений для текущего состава

Среди {_n(total['previous_priced'])} пар «метка и CUSIP» с условной ценой на предыдущем сигнале зарегистрировано {gap_sum} разрывов на следующем. Из них {total['gap_exit']} связаны с выходом метки из состава, {total['gap_unknown_cusip']} с потерей однозначного CUSIP, {total['gap_changed_cusip']} со сменой ключа, {total['gap_no_assignment']} с отсутствием назначения при том же ключе и {total['gap_no_price']} с назначением без условного номинала. Даты разрывов указаны в месячной таблице и сводке

| Сигнал | Первая сессия | Метка | Результат | Статус события |
| --- | --- | --- | --- | --- |
{cases}

Совпадение CUSIP и условная цена описывают архивный индекс. Касса, целые лоты и фактическое исполнение требуют отдельных свидетельств. Историческая доступность версии и торговый статус имеют значение UNKNOWN, подача и охват широкого рынка - STOP
"""


def _write_rows(path, columns, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {key: value if value is not None else "UNKNOWN" for key, value in row.items()}
            for row in rows
        )


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("data", type=Path)
    parser.add_argument("--signal")
    key = parser.add_mutually_exclusive_group()
    key.add_argument("--issue")
    key.add_argument("--ticker")
    args = parser.parse_args()
    if bool(args.signal) != bool(args.issue or args.ticker):
        parser.error("Укажите --signal вместе с --issue или --ticker")

    sys.path.insert(0, str(args.repo.resolve() / "research/hq_reviews"))
    from r127 import feed

    try:
        if args.signal:
            result = query(feed, args.data, args.signal, args.issue, args.ticker)
        else:
            summary, months, unmatched, examples = analyze(feed, args.data)
            manuscript = _section(summary, examples)
    except OSError:
        raise SystemExit("Не удалось прочитать разрешенный вход R127") from None

    args.output.mkdir(parents=True, exist_ok=False)
    if args.signal:
        _write_json(args.output / "query.json", result)
    else:
        _write_rows(args.output / "months.csv", MONTH_FIELDS, months)
        _write_rows(args.output / "unmatched.csv", UNMATCHED_FIELDS, unmatched)
        _write_rows(args.output / "controls.csv", POINT_FIELDS, examples)
        _write_json(args.output / "summary.json", summary)
        (args.output / "section.md").write_text(manuscript, encoding="utf-8")


if __name__ == "__main__":
    main()
