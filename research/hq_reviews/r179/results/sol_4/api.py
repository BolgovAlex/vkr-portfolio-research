"""Подачи, исполнения и отклонения от отметки в архиве R67"""

from fractions import Fraction

from r179 import feed


def _check_deals(period):
    sent = [decision for decision in period.snap.positions if decision.sent]
    orders = {d.security: (d.sent, d.mark, d.limit) for d in sent}
    trades = period.trades
    feed.require(
        len(sent) == len(orders) == len(trades) == len({d.security for d in trades}),
        "Полнота и уникальность подач",
    )
    for d in trades:
        feed.require(
            orders.get(d.security) == (d.order, d.mark, d.limit)
            and d.execution == period.days[0].date and period.signal < d.execution,
            "Связь подачи и исполнения",
        )
        feed.require(
            type(d.fill) is int and d.fill * d.order >= 0 and abs(d.fill) <= abs(d.order),
            "Подписанное количество",
        )
        if d.fill:
            feed.require(
                d.price is not None and d.price > 0 and d.fee == abs(d.fill) * d.price * feed.FEE,
                "Цена и комиссия исполнения",
            )
        else:
            feed.require(d.price is None and d.fee == 0, "Отказ")


def _gap(deal):
    return deal.fill * (deal.price - deal.mark) if deal.fill else None


def _filled_mark(deal):
    return abs(deal.fill) * deal.mark


def _bp(amount, marked):
    return amount * 10_000 / marked if marked else None


def _row(deal):
    mark = _filled_mark(deal)
    gap = _gap(deal)
    remaining = deal.order - deal.fill
    return dict(
        security=deal.security, execution=deal.execution, phase=feed.phase(deal.execution),
        order=deal.order, fill=deal.fill, unfilled=remaining,
        mark_usd=feed.fmt(deal.mark), limit_usd=feed.fmt(deal.limit),
        price_usd=feed.fmt(deal.price), filled_mark_usd=feed.fmt(mark),
        gap_usd=feed.fmt(gap), gap_bp=feed.fmt(_bp(gap, mark), 8),
        fee_usd=feed.fmt(deal.fee), fee_bp=feed.fmt(_bp(deal.fee, mark), 8),
        unfilled_mark_usd=feed.fmt(abs(remaining) * deal.mark),
    )


def _summary(trades):
    filled = [d for d in trades if d.fill]
    mark = sum((_filled_mark(d) for d in filled), Fraction(0))
    submitted_mark = sum((abs(d.order) * d.mark for d in trades), Fraction(0))
    gap = sum((_gap(d) for d in filled), Fraction(0))
    fee = sum((d.fee for d in filled), Fraction(0))
    unfilled_mark = submitted_mark - mark
    unfilled_pct = 100 * unfilled_mark / submitted_mark if submitted_mark else None
    return dict(
        submitted=len(trades), filled=len(filled), rejected=len(trades) - len(filled),
        mark_usd=feed.fmt(mark), gap_usd=feed.fmt(gap), gap_bp=feed.fmt(_bp(gap, mark), 8),
        fee_usd=feed.fmt(fee), fee_bp=feed.fmt(_bp(fee, mark), 8),
        unfilled_mark_usd=feed.fmt(unfilled_mark), submitted_mark_usd=feed.fmt(submitted_mark),
        unfilled_pct=feed.fmt(unfilled_pct, 8), bp_status="OK" if mark else "UNKNOWN",
    )


def _by_side(trades):
    return dict(
        all=_summary(trades),
        buys=_summary([d for d in trades if d.order > 0]),
        sells=_summary([d for d in trades if d.order < 0]),
    )


def execution(p):
    """Связать сохраненный сигнал с исполнениями после него"""
    _check_deals(p)
    return dict(
        **_by_side(p.trades), phase=feed.phase(p.closing.date),
        rows=[_row(deal) for deal in p.trades],
    )


def _top(adverse, score):
    ranked = sorted(adverse, key=lambda item: (-score(item[1]), item[1].execution, item[1].security))
    return [dict(signal=signal, **_row(deal)) for signal, deal in ranked[:3]]


def _annual(periods):
    trades = [d for p in periods for d in p.trades]
    adverse = [(p.signal, d) for p in periods for d in p.trades if d.fill and _gap(d) > 0]
    by_usd = _top(adverse, _gap)
    by_bp = _top(adverse, lambda d: _bp(_gap(d), _filled_mark(d)))

    trade_fee = sum((d.fee for d in trades), Fraction(0))
    daily_fee = sum((day.commission for p in periods for day in p.days), Fraction(0))
    feed.require(trade_fee == daily_fee, "Годовая сверка комиссий")
    executed_turnover = sum((abs(d.fill) * d.price for d in trades if d.fill), Fraction(0))

    return dict(
        **_by_side(trades), phase=feed.phase(periods[-1].closing.date), conditional_from=feed.FIRST,
        top_gap_usd=by_usd, top_gap_bp=by_bp, same_worst=by_usd[0] == by_bp[0] if by_usd else None,
        commission_check=dict(
            trades_usd=feed.fmt(trade_fee), daily_usd=feed.fmt(daily_fee),
            difference_usd=feed.fmt(trade_fee - daily_fee),
            execution_turnover_usd=feed.fmt(executed_turnover),
            tariff_bp=feed.fmt(_bp(trade_fee, executed_turnover), 8),
        ),
    )


def study():
    """Подготовить отчеты по 36 сигналам и три годовые сводки"""
    cases = []
    histories = {book: [] for book in feed.BOOKS}
    for p in feed.cases():
        cases.append(dict(book=p.book, signal=p.signal, result=execution(p)))
        histories[p.book].append(p)
    return dict(cases=cases, annual={book: _annual(history) for book, history in histories.items()})
