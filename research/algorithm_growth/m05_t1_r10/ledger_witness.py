"""Подготовить приватные входы для сверки восстановленной книги."""

from datetime import date
from decimal import Decimal

import pandas as pd

ORIGIN = date(2018, 4, 30)
TERMINAL = date(2019, 5, 1)
MARK = "nominal_close_candidate_usd"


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
    tape = rights.economic_tape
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
        (
            term
            for term in rights.dividends
            if term.ex_date in days and term.child in issues
        ),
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
    return issues, spin_offs, split_fractions, locked_dividends


def build_witness(inputs, rights, trace):
    """Выбрать календарь, события и марки, достаточные для денежной сверки."""
    marks, actions, _, clocks, releases, *_ = inputs
    days = tuple(clocks)
    if (
        not days
        or days != tuple(sorted(set(days)))
        or (days[0], days[-1])
        != (
            ORIGIN,
            TERMINAL,
        )
    ):
        raise ValueError("Календарь ленты выходит за границы M05-T1")
    dates = [day.isoformat() for day in days]
    if dates != [row["date"] for row in trace["daily_common"]]:
        raise ValueError("Календарь трассы расходится с лентой")

    issues, sales = set(), set()
    day_set = set(days)
    for day, issue, quantity, *_ in trace["fills_common"]:
        fill_day = date.fromisoformat(day)
        if fill_day not in day_set:
            raise ValueError("Исполнение вне календаря M05-T1")
        issues.add(issue)
        if Decimal(quantity) < 0:
            sales.add(fill_day)

    issues, spin_offs, split_fractions, locked_dividends = linked_rights(
        rights, day_set, issues
    )
    events = []
    for day in days:
        dated = actions.get(day, {})
        events.extend(
            event_record(day, issue, dated[issue])
            for issue in sorted(issues & dated.keys())
        )

    terminal_marks = {}
    timestamp = pd.Timestamp(TERMINAL)
    for issue in sorted(issues):
        try:
            mark = marks.at[(timestamp, issue), MARK]
        except KeyError:
            continue
        if pd.notna(mark):
            terminal_marks[issue] = str(mark)

    return {
        "dates": dates,
        "releases": {
            day.isoformat(): releases[day].isoformat() for day in sorted(sales)
        },
        "events": events,
        "spin_offs": spin_offs,
        "split_fractions": split_fractions,
        "locked_dividends": locked_dividends,
        "terminal_marks": terminal_marks,
    }
