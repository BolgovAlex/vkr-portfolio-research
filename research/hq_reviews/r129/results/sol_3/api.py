"""Плановый календарь денежных требований прежнего держателя"""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date

from r128.results.sol_3.api import rights


END = "2021-12-31"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class SessionCalendar:
    """Проверенный календарь для повторного применения на отдельных путях"""

    days: tuple[str, ...]

    def __init__(self, sessions):
        if not isinstance(sessions, (list, tuple)):
            raise ValueError("sessions: EXPECTED_SESSION_LIST")
        previous = ""
        for day in sessions:
            try:
                valid = date.fromisoformat(day).isoformat() == day
            except (TypeError, ValueError):
                valid = False
            if not valid or not previous < day <= END:
                raise ValueError("sessions: INVALID_SESSION_CALENDAR")
            previous = day
        object.__setattr__(self, "days", tuple(sessions))

    def openings(self, payable_on):
        if payable_on is None or not self.days or payable_on < self.days[0]:
            return None, None
        first = bisect_left(self.days, payable_on)
        later = bisect_right(self.days, payable_on)
        return (
            self.days[first] if first < len(self.days) else None,
            self.days[later] if later < len(self.days) else None,
        )


def assess(old, new, security_id, days, rows, actions, calendar):
    """Возвращает исходную диагностику R128 и календарь без повторного вызова rights"""
    if not isinstance(days, (list, tuple)) or not days:
        raise ValueError("days: EXPECTED_NONEMPTY_SESSION_LIST")
    state = rights(old, new, security_id, days[-1], rows, actions, expected_days=days)
    records = []
    for event in state["events"]:
        if event["kind"] != "dividend" or event["ownership"] != "OLD_HOLDER":
            continue
        term = event["payable_on"]
        first, later = calendar.openings(term)
        reason = event["reason"]
        if event["payable_status"] == "AFTER_WINDOW" and reason != "PAYMENT_OUTSIDE_WINDOW":
            reason += "|PAYMENT_OUTSIDE_WINDOW"
        elif term is not None and first is None:
            reason += "|FIRST_SESSION_OUTSIDE_WINDOW"
        elif term is not None and later is None:
            reason += "|NEXT_OPEN_OUTSIDE_WINDOW"
        records.append(dict(
            day=event["day"],
            amount_usd=event["amount_usd"],
            payable_on=term,
            first_session=first,
            next_open=later,
            spendable=UNKNOWN,
            reason=reason,
        ))
    return state, records


def schedule(old, new, security_id, days, rows, actions, sessions):
    """Условия на одну старую акцию после входа и плановые открытия по XNYS"""
    calendar = sessions if isinstance(sessions, SessionCalendar) else SessionCalendar(sessions)
    return assess(old, new, security_id, days, rows, actions, calendar)[1]
