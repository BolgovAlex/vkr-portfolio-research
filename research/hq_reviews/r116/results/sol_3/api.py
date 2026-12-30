"""Денежное право в одну сессию S04 без записи в счет"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction


AFTER_WINDOW = "AFTER_WINDOW"
UNRESOLVED = "unresolved_cash_amount_or_payment"
DIVIDEND = "dividends"
SPLIT = "splits"
FIELDS = (
    "signal", "issue", "date", "entry", "kind", "status", "factor",
    "basis_failure", "cash_failure", "cash", "due", "fix", "fix_due",
)


@dataclass(frozen=True)
class EconomicEvent:
    issue: int
    session: str
    kind: str
    paths: tuple[tuple[str, bool], ...]
    status: str
    factor: Fraction
    basis_failure: bool
    cash_failure: bool
    rate_before: Fraction | None
    due_before: str | None
    rate: Fraction | None
    due: str | None
    corrected: bool

    @property
    def key(self):
        return self.issue, self.session, self.kind


def _iso_day(value):
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError(f"INVALID_DATE: {value!r}")
    return day


def _terms(rate, due, session):
    rate = Fraction(rate) if rate else None
    if rate is not None and rate < 0:
        raise ValueError("NEGATIVE_RATE")
    if due and due != AFTER_WINDOW and _iso_day(due) < session:
        raise ValueError("DUE_BEFORE_EVENT")
    return rate, due or None


def _path_event(row):
    if not isinstance(row, dict) or any(
        not isinstance(row.get(field), str) for field in FIELDS
    ):
        raise ValueError("INVALID_EVENT_FIELDS")
    try:
        issue = row["issue"]
        if not issue.isascii() or not issue.isdecimal() or int(issue) <= 0:
            raise ValueError("INVALID_ISSUE")
        session = _iso_day(row["date"])
        if _iso_day(row["signal"]) > session:
            raise ValueError("SIGNAL_AFTER_EVENT")
        if row["kind"] not in (DIVIDEND, SPLIT) or not row["status"]:
            raise ValueError("INVALID_EVENT_KIND_OR_STATUS")
        if any(row[field] not in ("0", "1") for field in (
            "entry", "basis_failure", "cash_failure"
        )):
            raise ValueError("INVALID_EVENT_FLAG")
        factor = Fraction(row["factor"])
        if factor <= 0:
            raise ValueError("NONPOSITIVE_EVENT_FACTOR")
        rate_before, due_before = _terms(row["cash"], row["due"], session)
        if row["status"] == UNRESOLVED and rate_before == 0:
            rate_before = None
        fix_rate, fix_due = _terms(row["fix"], row["fix_due"], session)
        if row["kind"] == SPLIT and any(
            term is not None for term in (rate_before, due_before, fix_rate, fix_due)
        ):
            raise ValueError("CASH_TERMS_ON_NONCASH_EVENT")
        if (rate_before is not None and fix_rate is not None) or (
            due_before is not None and fix_due is not None
        ):
            raise ValueError("CORRECTION_REPLACES_KNOWN_FACT")
    except (ValueError, ZeroDivisionError) as exc:
        raise ValueError(f"{row['issue']}/{row['date']}/{row['kind']}: {exc}") from exc

    return EconomicEvent(
        issue=int(issue),
        session=row["date"],
        kind=row["kind"],
        paths=((row["signal"], row["entry"] == "1"),),
        status=row["status"],
        factor=factor,
        basis_failure=row["basis_failure"] == "1",
        cash_failure=row["cash_failure"] == "1",
        rate_before=rate_before,
        due_before=due_before,
        rate=fix_rate if fix_rate is not None else rate_before,
        due=fix_due if fix_due is not None else due_before,
        corrected=fix_rate is not None or fix_due is not None,
    )


def _agreed(events, field):
    values = {value for event in events if (value := getattr(event, field)) is not None}
    if len(values) > 1:
        raise ValueError(f"{events[0].key}: INCONSISTENT_{field.upper()}")
    return next(iter(values), None)


def _collapse(copies):
    first = copies[0]
    if len(copies) == 1:
        return first

    paths = tuple(sorted(event.paths[0] for event in copies))
    if len(paths) != 2 or (paths[0][1], paths[1][1]) != (False, True) or (
        paths[0][0] == paths[1][0]
    ):
        raise ValueError(f"{first.key}: INVALID_NEIGHBOR_PATHS")
    return EconomicEvent(
        issue=first.issue,
        session=first.session,
        kind=first.kind,
        paths=paths,
        status=_agreed(copies, "status"),
        factor=_agreed(copies, "factor"),
        basis_failure=any(event.basis_failure for event in copies),
        cash_failure=any(event.cash_failure for event in copies),
        rate_before=_agreed(copies, "rate_before"),
        due_before=_agreed(copies, "due_before"),
        rate=_agreed(copies, "rate"),
        due=_agreed(copies, "due"),
        corrected=any(event.corrected for event in copies),
    )


def economic_events(events):
    """Сводит копии одного события по выпуску, дате и типу"""
    if not isinstance(events, list) or not events:
        raise ValueError("EVENTS_MUST_BE_A_NONEMPTY_LIST")

    by_kind = {}
    session_key = None
    for row in events:
        event = _path_event(row)
        key = event.issue, event.session
        if session_key is None:
            session_key = key
        if key != session_key:
            raise ValueError(f"{key}: DIFFERENT_ISSUE_OR_SESSION")
        by_kind.setdefault(event.kind, []).append(event)
    return tuple(_collapse(by_kind[kind]) for kind in sorted(by_kind))


def entitlement(events, prior_quantity):
    """Считает право на старые акции в подтвержденной единице денежного события"""
    if prior_quantity is not None and (
        type(prior_quantity) not in (int, Fraction) or prior_quantity < 0
    ):
        raise ValueError("INVALID_PRIOR_QUANTITY")

    actions = economic_events(events)
    cash = next((event for event in actions if event.kind == DIVIDEND), None)
    if cash is None:
        return dict(rate=None, due=None, old_right=None, new_right=None, free_delta=0)

    old_right = None
    if prior_quantity == 0:
        old_right = 0
    elif prior_quantity is not None and cash.rate is not None and not any(
        event.basis_failure for event in actions
    ):
        old_right = cash.rate * prior_quantity
    return dict(rate=cash.rate, due=cash.due, old_right=old_right, new_right=0, free_delta=0)
