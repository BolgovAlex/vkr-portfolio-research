"""Подготовить приватные входы для сверки книг М05-T2."""

from datetime import date
from decimal import Decimal

import pandas as pd


MARK = "nominal_close_candidate_usd"
WINDOWS = {
    "2017-03-31": ("2018-04-03", 13, "LockedDividendTape"),
    "2018-04-30": ("2019-05-01", 13, "LockedDividendTape"),
    "2020-12-31": ("2021-12-31", 12, "RightsTape"),
}


def optional_text(value):
    return str(value) if pd.notna(value) else None


def event_record(day, issue, event):
    return {
        "day": day.isoformat(),
        "id": issue,
        "split_ratio": optional_text(event.split_ratio),
        "cash_usd": optional_text(event.cash_usd),
        "payable_on": (
            pd.Timestamp(event.payable_on).date().isoformat()
            if pd.notna(event.payable_on)
            else None
        ),
        "basis_failure": bool(event.basis_failure),
        "cash_failure": bool(event.cash_failure),
        "event_type": optional_text(event.event_type),
        "evidence": optional_text(event.event_evidence),
        "status": optional_text(event.event_status),
    }


def linked_rights(rights, days, issues):
    if type(rights).__name__ == "LockedDividendTape":
        tape, dividends = rights.economic_tape, rights.dividends
    elif type(rights).__name__ == "RightsTape":
        tape, dividends = rights, ()
    else:
        raise ValueError(f"Неизвестный тип ленты прав {type(rights).__name__}")

    spin_keys = sorted(key for key in tape.spin_offs if key[0] in days)
    split_keys = sorted(key for key in tape.split_fractions if key[0] in days)
    while True:
        inherited = {
            tape.spin_offs[key].child for key in spin_keys if key[1] in issues
        } | {tape.split_fractions[key] for key in split_keys if key[1] in issues}
        if inherited <= issues:
            break
        issues = issues | inherited

    spin_offs = []
    for day, parent in spin_keys:
        if parent not in issues:
            continue
        grant = tape.spin_offs[day, parent]
        spin_offs.append(
            {
                "day": day.isoformat(),
                "parent": parent,
                "child": grant.child,
                "numerator": grant.numerator,
                "denominator": grant.denominator,
            }
        )
    split_fractions = [
        {
            "day": day.isoformat(),
            "parent": parent,
            "child": tape.split_fractions[day, parent],
        }
        for day, parent in split_keys
        if parent in issues
    ]
    terms = sorted(
        (term for term in dividends if term.ex_date in days and term.child in issues),
        key=lambda term: (term.ex_date, term.child),
    )
    locked_dividends = [
        {
            "day": term.ex_date.isoformat(),
            "child": term.child,
            "alias": term.alias,
            "payable_on": term.pay_date.isoformat(),
            "amount_usd": str(term.amount_usd),
            "source": term.source,
        }
        for term in terms
    ]
    return issues, {
        "spin_offs": spin_offs,
        "split_fractions": split_fractions,
        "locked_dividends": locked_dividends,
        "locked_ids": sorted(issues & tape.locked_ids),
        "valuation_only": sorted(
            (day.isoformat(), issue)
            for day, issue in tape.valuation_only
            if day in days and issue in issues
        ),
    }


def build_witness(inputs, rights, trace):
    """Выбрать события, расчетные даты и цены для денежной сверки."""
    marks, actions, signals, clocks, releases, *_ = inputs
    days = tuple(clocks)
    if len(days) != 253 or days != tuple(sorted(set(days))):
        raise ValueError("Нужны 253 последовательные оценки ленты М05-T2")
    dates = [day.isoformat() for day in days]
    rights_type = type(rights).__name__
    if WINDOWS.get(dates[0]) != (dates[-1], len(signals), rights_type):
        raise ValueError(
            f"Чужой календарь или тип прав {dates[0]}..{dates[-1]}, "
            f"{len(signals)} решений, {rights_type}"
        )
    if trace["stop"] is not None or dates != [row["date"] for row in trace["daily_common"]]:
        raise ValueError("Календарь полной трассы расходится с лентой")

    day_set = set(days)
    scheduled_exec = {}
    for signal, frame in sorted(signals.items()):
        execution = pd.Timestamp(frame.next_scheduled_session.iloc[0]).date()
        if signal not in day_set or execution not in day_set or execution <= signal:
            raise ValueError(f"Расходится календарь решения {signal} -> {execution}")
        scheduled_exec[signal.isoformat()] = execution.isoformat()
    if scheduled_exec.keys() != trace["decisions"].keys():
        raise ValueError("Не совпадают даты решений в трассе и ленте")

    issues, sales = set(), set()
    for day, issue, quantity, *_ in trace["fills_common"]:
        fill_day = date.fromisoformat(day)
        if fill_day not in day_set:
            raise ValueError("Исполнение вне календаря М05-T2")
        issues.add(issue)
        if Decimal(quantity) < 0:
            sales.add(fill_day)

    issues, right_rows = linked_rights(rights, day_set, issues)
    events = []
    for day in days:
        dated = actions.get(day, {})
        events.extend(
            event_record(day, issue, dated[issue])
            for issue in sorted(issues & dated.keys())
        )

    # Штатная панель уже включает масштабирование сценария, в том числе для алиасов прав
    daily_marks = {day: {} for day in dates}
    prices = marks[MARK]
    in_span = prices.index.get_level_values("date").isin(pd.DatetimeIndex(days))
    relevant = prices.index.get_level_values("security_id").isin(issues)
    for (timestamp, issue), price in prices.loc[in_span & relevant].dropna().items():
        daily_marks[timestamp.date().isoformat()][issue] = str(price)

    return {
        "dates": dates,
        "scheduled_exec": scheduled_exec,
        "rights_type": rights_type,
        "releases": {
            day.isoformat(): releases[day].isoformat() for day in sorted(sales)
        },
        "events": events,
        **right_rows,
        "daily_marks": daily_marks,
        "terminal_marks": daily_marks[dates[-1]],
    }
