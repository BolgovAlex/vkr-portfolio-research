"""Остаток ISRG и порог заключительной оценки M03 R2"""

from fractions import Fraction

from r180 import feed


def _quantity(value):
    qty = Fraction(value)
    feed.require(qty.denominator == 1, "Целое количество ISRG")
    return qty.numerator


def _isrg_fills(book):
    fills = {}
    for day, security, qty, price, fee in book.fills:
        if security == feed.ISRG:
            qty, price, fee = _quantity(qty), Fraction(price), Fraction(fee)
            feed.require(day not in fills and qty != 0 and price > 0 and fee >= 0, "Исполнение ISRG")
            fills[day] = qty, price, fee
    return fills


def _shares_at(day, fills, split, ratio):
    # Масштаб количества меняется один раз, с даты вступления сплита в силу
    return sum(
        qty * (ratio if fill_day < split <= day else 1)
        for fill_day, (qty, _, _) in fills.items()
        if fill_day <= day
    )


def _orders(book, fills, split, ratio):
    rows, matched = [], set()
    for signal, decision in book.decisions.items():
        after = decision["after_trade"]
        day = after["execution_session"]
        before_qty = _shares_at(signal, fills, split, ratio)
        after_qty = _shares_at(day, fills, split, ratio)
        feed.require(
            before_qty == _quantity(decision["signal_positions"].get(feed.ISRG, 0)) >= 0
            and after_qty == _quantity(after["positions"].get(feed.ISRG, 0)) >= 0,
            "Перенос количества ISRG",
        )

        orders = [row for row in book.orders[signal] if row[0] == feed.ISRG]
        feed.require(len(orders) <= 1, "Повтор подачи ISRG")
        if not orders:
            feed.require(day not in fills, "Исполнение ISRG без подачи")
            continue
        _, submitted, limit = orders[0]
        qty, limit = _quantity(submitted), Fraction(limit)
        fill, price, fee = fills.get(day, (0, None, Fraction(0)))
        feed.require(
            qty != 0 and limit > 0 and 0 <= Fraction(fill, qty) <= 1,
            "Связь подачи и исполнения ISRG",
        )
        if fill:
            matched.add(day)
        rows.append(dict(
            signal=signal, execution=day, submitted=qty, filled=fill,
            signal_shares=before_qty, closing_shares=after_qty,
            limit_usd=feed.fmt(limit, 6), fill_price_usd=feed.fmt(price, 6), fee_usd=feed.fmt(fee, 6),
        ))
    feed.require(matched == fills.keys(), "Непривязанное исполнение ISRG")
    return rows


def holding(book):
    """Восстановить ISRG по исполнениям и подтвердить остаток на закрытии"""
    evidence = book.evidence
    split = evidence["issuer_split_effective"]
    ratio = _quantity(evidence["issuer_split_new_for_old"])
    valuation = evidence["first_missing_close"]
    end = book.end
    mark = Fraction(evidence["last_added_close_usd"])
    feed.require(
        evidence["security_id"] == feed.ISRG and ratio > 0 and mark > 0
        and book.daily[0].date < split <= evidence["last_existing_mark"] < valuation <= end.date
        and evidence["last_added_close"] == end.date
        and evidence["trade_keys_added"] == evidence["cash_events_added"]
        == evidence["existing_trade_keys_suppressed"] == 0,
        "Границы оценки ISRG",
    )
    fills = _isrg_fills(book)
    rows = _orders(book, fills, split, ratio)
    before_split = [qty for day, (qty, _, _) in fills.items() if day < split]
    shares = _shares_at(end.date, fills, split, ratio)
    after = book.decisions[max(book.decisions)]["after_trade"]
    feed.require(
        after["execution_session"] == end.date
        and all(_quantity(qty) == 0 for key, qty in after["positions"].items() if key != feed.ISRG)
        and shares * mark == end.equity
        and end.cash + end.sales + end.rights + end.equity == end.nav,
        "Состав и сумма заключительного NAV",
    )

    refused = [row for row in rows if row["submitted"] < 0 and row["filled"] == 0]
    reasons = {k: v for k, v in book.refusals.items() if v}
    refusal_reason = next(iter(reasons)) if len(reasons) == 1 and sum(reasons.values()) == len(refused) else None
    return dict(
        shares=shares, equity_usd=feed.fmt(end.equity, 6), refused_sales=len(refused),
        first_refusal=refused[0]["execution"] if refused else None, last_fill=max(fills, default=None),
        valuation_start=valuation, asof=end.date, last_mark_usd=feed.fmt(mark, 6),
        split_date=split, split_new_for_old=ratio,
        bought_before_split=sum(q for q in before_split if q > 0),
        sold_before_split=-sum(q for q in before_split if q < 0),
        shares_before_split=sum(before_split), shares_after_split=sum(before_split) * ratio,
        net_fills_after_split=sum(q for day, (q, _, _) in fills.items() if day >= split),
        first_refusal_signal=refused[0]["signal"] if refused else None,
        last_refusal=refused[-1]["execution"] if refused else None,
        refused_sale_shares=-sum(row["submitted"] for row in refused),
        refused_before_valuation=sum(row["execution"] < valuation for row in refused),
        refused_from_valuation=sum(row["execution"] >= valuation for row in refused),
        refusal_reason=refusal_reason,
        refusal_reason_status="NONE" if not refused else "KNOWN" if refusal_reason else "UNKNOWN",
        shares_at_valuation_start=_shares_at(valuation, fills, split, ratio),
        valuation_only_marks=evidence["valuation_only_marks"],
        held_signals_from_valuation=sum(
            signal >= valuation and _quantity(decision["signal_positions"].get(feed.ISRG, 0)) > 0
            for signal, decision in book.decisions.items()
        ),
        orders=rows,
    )


def _threshold(p, h_shares, m_shares):
    mark = Fraction(p.h.evidence["last_added_close_usd"])
    h, m = p.h.end, p.m.end
    base = (h.cash + h.sales + h.rights) - (m.cash + m.sales + m.rights)
    shares_diff = h_shares - m_shares
    full = h.nav - m.nav
    feed.require(
        h.date == m.date and mark == Fraction(p.m.evidence["last_added_close_usd"])
        and full == base + shares_diff * mark,
        "Полная разность NAV",
    )
    price = -base / shares_diff if shares_diff else None
    if price is None:
        kind = "ALL" if base == 0 else "NONE"
        reason = "EQUAL_OTHER_NAV" if base == 0 else "ZERO_ISRG_SLOPE"
    elif price < 0:
        kind, reason, price = "NONE", "NEGATIVE_TIE_PRICE", None
    else:
        kind, reason = "POINT", None
    return dict(
        kind=kind, price=feed.exact(price), mark_usd=feed.fmt(mark, 6), full_usd=feed.fmt(full, 6),
        reason=reason, price_usd=feed.fmt(price, 6), other_nav_diff_usd=feed.fmt(base, 6),
        shares_diff=shares_diff, price_minus_mark_usd=feed.fmt(price - mark if price is not None else None, 6),
        price_change_pct=feed.fmt(100 * (price / mark - 1) if price is not None else None),
    )


def threshold(p):
    """Найти точную цену равенства при неизменных прочих компонентах NAV"""
    return _threshold(p, holding(p.h)["shares"], holding(p.m)["shares"])


def study():
    """Подготовить четыре сверки остатков и три чувствительности"""
    books = {key: holding(feed.book(key)) for key in feed.KEYS}
    cases = [
        dict(pair=p.key, result=_threshold(p, books[p.h.key]["shares"], books[p.m.key]["shares"]))
        for p in feed.cases()
    ]
    return dict(cases=cases, books=books)
