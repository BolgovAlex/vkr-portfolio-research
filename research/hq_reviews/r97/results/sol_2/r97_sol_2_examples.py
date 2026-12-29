"""Изолированные вымышленные свидетельства для проводки и авторских тестов"""

import csv
from copy import deepcopy

from r97_sol_2_checks import ledger


CODE = "CUSIP.ZZ0000001"
OTHER = "CUSIP.ZZ0000002"


def calendars(root):
    path = root / "research/hq_reviews/r82/shared/calendar.csv"
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    return {year: [row for row in rows if row["year"] == year] for year in ledger.YEARS}


def account(when, cash, stock=None, rights=(), unsettled=()):
    stock = {} if stock is None else stock
    marks = dict.fromkeys(stock, 1000)
    equity = ledger.CENT * sum(stock[code] * marks[code] for code in stock)
    return dict(model="H", date=when, cash_micro=cash, stock=stock, marks_cents=marks,
                rights=list(rights), unsettled=list(unsettled),
                nav_micro=cash + equity + sum(row["amount_micro"] for row in (*rights, *unsettled)))


def empty_actions(rights=()):
    return dict(status="OK", earned=[], paid=[], rights=list(rights), earned_micro=0, paid_micro=0)


def request(calendar, when, previous, close_mark, orders=(), fills=(), actions=None, reserve=0):
    dates = ledger.Calendar(when[:4], calendar)
    return dict(op="day", synthetic=True, year=when[:4], model="H", date=when, signal=dates.owner(when),
                calendar=calendar, account=previous, actions=actions if actions is not None else empty_actions(),
                orders=list(orders), reserve_micro=reserve,
                close=dict(status="OK", prices_cents=close_mark, fills=list(fills)))


def examples(year, calendar):
    dates = ledger.Calendar(year, calendar)
    first = dates.trading[1]
    opening = account(dates.start, ledger.START_NAV)
    buy = dict(security_id=CODE, held=0, change=100, limit_cents=1001, required_exit=False)
    bought = dict(security_id=CODE, change=100, filled=100, price_cents=1001, fee_micro=300_300,
                  required_exit=False, release=None)
    purchase = request(calendar, first, opening, {CODE: 1000}, [buy], [bought], reserve=1_001_300_300)

    signal = dates.signals[1]
    when = dates.trading[dates.trading.index(signal) + 1]
    right = dict(security_id=CODE, origin=first, planned=when, amount_micro=12_000_000)
    new = dict(security_id=CODE, origin=when, planned=ledger.OUTSIDE, amount_micro=5_000_000)
    actions = dict(status="OK", earned=[new], paid=[right], rights=[new], earned_micro=5_000_000, paid_micro=12_000_000)
    sell = dict(security_id=CODE, held=100, change=-100, limit_cents=1000, required_exit=True)
    release = dates.sale_dates(when)[1]
    sold = dict(security_id=CODE, change=-100, filled=-100, price_cents=1000, fee_micro=300_000,
                required_exit=True, release=release)
    sale = request(calendar, when, account(signal, 99_000_000_000, {CODE: 100}, [right]),
                   {CODE: 1002}, [sell], [sold], actions=actions)

    refuse = deepcopy(sale)
    refuse["orders"][0]["limit_cents"] = 1001
    refuse["close"]["fills"][0].update(filled=0, fee_micro=0, release=None)
    unknown = deepcopy(purchase)
    unknown["close"]["fills"][0]["price_cents"] = "UNKNOWN"
    conflict = deepcopy(purchase)
    conflict["close"]["fills"][0]["fee_micro"] = 300_000

    paid_at_signal = dict(right, planned=signal)
    prior = dates.trading[dates.trading.index(signal) - 1]
    payment = request(calendar, signal, account(prior, 99_000_000_000, {CODE: 100}, [paid_at_signal]), {CODE: 1000},
                      actions=dict(empty_actions(), paid=[paid_at_signal], paid_micro=12_000_000))

    pending = dict(security_id=CODE, origin=when, release=release, amount_micro=999_700_000)
    prior = dates.trading[dates.trading.index(release) - 1]
    settlement = request(calendar, release, account(prior, 99_012_000_000, rights=[new], unsettled=[pending]), {},
                         actions=empty_actions([new]))
    return dict(buy=purchase, sell_and_payment=sale, payment_at_signal=payment, release=settlement,
                refused_required_sale=refuse, missing_execution_price=unknown, fee_at_mark_instead_of_trade=conflict)
