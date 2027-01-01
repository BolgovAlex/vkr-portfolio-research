"""Денежная сверка по сохраненным оценкам R67"""

from collections import defaultdict
from fractions import Fraction

from r179 import feed


def _usd(fields):
    return {f"{name}_usd": feed.fmt(value) for name, value in fields.items()}


def _wait(balance):
    return balance.pending + balance.rights


def _balances(balance):
    return _usd(dict(
        cash=balance.cash,
        pending=balance.pending,
        rights=balance.rights,
        wait=_wait(balance),
    ))


def _close(balance):
    return dict(
        date=balance.date,
        phase=feed.phase(balance.date),
        **_balances(balance),
        nav_usd=feed.fmt(balance.nav),
        cash_with_wait_usd=feed.fmt(balance.cash + _wait(balance)),
        wait_bp_nav=feed.fmt(10_000 * _wait(balance) / balance.nav, 8),
    )


def _movement(opening, closing, earned, deals):
    buy_debit = net_sales = buy_fee = sell_fee = Fraction(0)
    for deal in deals:
        if not deal.fill:
            continue
        feed.require(deal.price is not None and deal.price > 0 and deal.fee >= 0, "Исполнение")
        nominal = abs(deal.fill) * deal.price
        if deal.fill > 0:
            buy_debit += nominal + deal.fee
            buy_fee += deal.fee
        else:
            net_sales += nominal - deal.fee
            sell_fee += deal.fee
    paid_net = opening.rights + earned - closing.rights
    settled = opening.pending + net_sales - closing.pending
    cash_change = closing.cash - opening.cash
    return dict(
        earned=earned,
        paid_net=paid_net,
        net_sales=net_sales,
        settled_sales_net=settled,
        buy_debit=buy_debit,
        buy_fee=buy_fee,
        sell_fee=sell_fee,
        cash_change=cash_change,
        cash_residual=cash_change - (paid_net + settled - buy_debit),
    )


def cashflows(p):
    """Сверить дневные остатки и восстановить чистое движение требований"""
    feed.require(isinstance(p, feed.Period) and bool(p.days), "Период")
    opening = p.snap.opening
    dates = [opening.date, *(day.date for day in p.days)]
    feed.require(
        opening.date == p.signal and all(a < b for a, b in zip(dates, dates[1:])),
        "Календарь кассы",
    )
    deals = {day.date: [] for day in p.days}
    for deal in p.trades:
        feed.require(deal.execution in deals, "Дата исполнения вне периода")
        deals[deal.execution].append(deal)

    totals = defaultdict(Fraction)
    rows = []
    residual_closes = 0
    before = opening
    for day in p.days:
        closing = day.closing
        movement = _movement(before, closing, day.earned, deals[day.date])
        feed.require(movement["buy_fee"] + movement["sell_fee"] == day.commission, "Комиссия дня")
        residual_closes += movement["cash_residual"] != 0
        for key, value in movement.items():
            totals[key] += value
        rows.append(dict(
            date=day.date,
            phase=feed.phase(day.date),
            **_balances(closing),
            **_usd(movement),
            cumulative=_usd({
                key: totals[key] for key in ("paid_net", "settled_sales_net", "cash_change")
            }),
        ))
        before = closing

    peak = max((day.closing for day in p.days), key=_wait)
    return dict(
        **_usd(totals),
        peak_wait_usd=feed.fmt(_wait(peak)),
        peak_date=peak.date,
        rights_closes=sum(day.closing.rights != 0 for day in p.days),
        residual_closes=residual_closes,
        cash_status="STOP" if residual_closes else "OK",
        credit_timing="UNKNOWN",
        opening=_close(opening),
        closing=_close(p.closing),
        next_signal=p.closing.date if p.closing.date in feed.SIGNALS else None,
        rows=rows,
    )


def _annual(path, residual_closes):
    feed.require(
        path[0].signal == feed.SIGNALS[0] and path[-1].closing.date == feed.END
        and all(a.closing == b.snap.opening for a, b in zip(path, path[1:])),
        "Стык годового пути",
    )
    days = [day for p in path for day in p.days]
    opening, closing = path[0].snap.opening, path[-1].closing
    totals = _movement(
        opening, closing, sum(day.earned for day in days),
        (deal for p in path for deal in p.trades),
    )
    peak = max((day.closing for day in days), key=_wait)
    pending_peak = max((day.closing for day in days), key=lambda balance: balance.pending)
    december = path[-1]
    december_open = december.snap.opening.rights
    december_earned = sum(day.earned for day in december.days)
    return dict(
        **_usd(totals),
        transitions=len(days),
        rights_closes=sum(day.closing.rights != 0 for day in days),
        pending_closes=sum(day.closing.pending != 0 for day in days),
        rights_period_closes=sum(p.closing.rights != 0 for p in path),
        residual_closes=residual_closes,
        cash_status="STOP" if residual_closes else "OK",
        credit_timing="UNKNOWN",
        peak_wait_usd=feed.fmt(_wait(peak)),
        peak_date=peak.date,
        peak=_close(peak),
        peak_pending_usd=feed.fmt(pending_peak.pending),
        peak_pending_date=pending_peak.date,
        opening=_close(opening),
        closing=_close(closing),
        december_rights=_usd(dict(
            opening=december_open,
            earned=december_earned,
            paid_net=december_open + december_earned - closing.rights,
            closing=closing.rights,
        )),
    )


def study():
    """Двенадцать смежных отчетов и денежный итог каждой книги"""
    cases = []
    paths = {book: [] for book in feed.BOOKS}
    residuals = dict.fromkeys(feed.BOOKS, 0)
    for p in feed.cases():
        result = cashflows(p)
        cases.append(dict(book=p.book, signal=p.signal, result=result))
        paths[p.book].append(p)
        residuals[p.book] += result["residual_closes"]
    annual = {book: _annual(paths[book], residuals[book]) for book in feed.BOOKS}
    return dict(cases=cases, annual=annual)
