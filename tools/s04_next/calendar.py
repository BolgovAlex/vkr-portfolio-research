"""Schedule standard US equity sale proceeds in the next-open ledger."""

from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, timedelta

from tools.stage_close.s04_execution import NextOpen
from tools.stage_close.s04_settlement import standard_settlement_date


@dataclass(frozen=True)
class Release:
    settlement_date: date
    first_open_with_proceeds: date
    session_distance: int


def calendar_releases(trade_days, settlement_days, last_trade_day):
    """An end-of-day settlement reaches buying power at a later opening."""
    trade_days = tuple(trade_days)
    settlement_days = tuple(settlement_days)
    if any(left >= right for left, right in zip(trade_days, trade_days[1:])):
        raise ValueError('Trading dates must be strictly increasing')
    releases = {}
    for index, day in enumerate(trade_days):
        if day > last_trade_day:
            break
        settlement = standard_settlement_date(day, settlement_days)
        release_index = bisect_right(trade_days, settlement)
        if release_index == len(trade_days):
            raise ValueError('Trading calendar ends before proceeds can fund the next opening')
        releases[day] = Release(settlement, trade_days[release_index], release_index - index)
    return releases


def observed_bank_holidays(year):
    """Bank holidays on which XNYS can still be open in the studied window."""
    october_8 = date(year, 10, 8)
    columbus = october_8 + timedelta(days=(-october_8.weekday()) % 7)
    veterans = date(year, 11, 11)
    if veterans.weekday() == 6:
        veterans += timedelta(days=1)
    yield columbus, 'columbus_day'
    if veterans.weekday() < 5:
        yield veterans, 'veterans_day'


class CalendarNextOpen(NextOpen):
    """Use the original journal with per-trade settlement and cash release dates."""

    def __init__(self, ledger, sessions, *, market_days, releases, active_fraction, cost_bps):
        super().__init__(ledger, sessions, active_fraction=active_fraction, cost_bps=cost_bps,
                         sale_settlement_sessions=0)
        first = bisect_right(market_days, self.sessions[0].day) - 1
        days = tuple(session.day for session in self.sessions)
        if first < 0 or days != tuple(market_days[first:first + len(days)]):
            raise ValueError('Journal requires contiguous market sessions')
        self.sale_releases = {day: releases[day] for day in days if day in releases}

    def _advance(self, day, opens, closes, status, before, payments, unresolved, blackout):
        if any(order.quantity < 0 for order in self.orders):
            release = self.sale_releases.get(day)
            if release is None:
                raise ValueError('No settlement and cash-release dates for scheduled sales')
            self.sale_settlement_sessions = release.session_distance
        else:
            self.sale_settlement_sessions = 0
        previous = len(self.trace)
        result = super()._advance(day, opens, closes, status, before, payments, unresolved, blackout)
        for row in self.trace[previous:]:
            if row['kind'] == 'fill' and row['quantity'] < 0:
                row['settlement_date'] = release.settlement_date
                row['first_open_with_proceeds'] = release.first_open_with_proceeds
            elif row['kind'] == 'sales_settled':
                row['kind'] = 'sale_cash_available_at_open'
        return result
