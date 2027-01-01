"""Перенос TEST-счета по фактическим исполнениям"""

from r160 import feed


def advance(s, p, sold, bought):
    feed.validate(s)
    if not isinstance(p, feed.Order) or not feed.vector(p.buy) or not feed.vector(p.sell):
        raise ValueError("STOP пакет заявок")
    planned = feed.order(s, p.q)
    if p != planned:
        raise ValueError("STOP пакет не соответствует входящему счету")
    if planned.free < 0:
        raise ValueError("STOP на покупку не хватает свободной кассы")
    if not planned.ok:
        raise ValueError("STOP исходный пакет не проходит лимиты")
    if not feed.vector(sold) or not feed.vector(bought):
        raise ValueError("STOP вектор исполнений")
    if any(n > k for n, k in zip(sold, planned.sell, strict=True)) or any(
        n > k for n, k in zip(bought, planned.buy, strict=True)
    ):
        raise ValueError("STOP исполнение превышает заявку")
    if sold != planned.sell and any(bought):
        raise ValueError("STOP покупка до полного подтверждения продаж")

    qty = tuple(q - a + b for q, a, b in zip(s.qty, sold, bought, strict=True))
    actual = feed.order(s, qty)
    if actual.free < 0:
        raise ValueError("STOP на исполнение не хватает свободной кассы")

    nav_after = actual.free + s.pending + s.rights + actual.credit + actual.stock
    if nav_after != actual.nav:
        raise ArithmeticError("STOP баланс после исполнений")

    price, dividends, h, b = feed.following(s)
    paid = s.pending + s.rights
    new_rights = feed.value(dividends, qty)
    next_book = feed.Book(
        name=s.name + "-next",
        price=price,
        qty=qty,
        cash=actual.free + paid + actual.credit,
        pending=0,
        rights=new_rights,
        H=h,
        B=b,
    )
    revaluation = feed.value(price, qty) - actual.stock
    if next_book.nav - s.nav != -actual.fee - actual.slip + revaluation + new_rights:
        raise ArithmeticError("STOP разложение NAV между сигналами")

    over_issues = tuple(
        label for label, price_cents, shares in zip(feed.LABELS, s.price, qty, strict=True)
        if 10 * price_cents * feed.CENT * shares > nav_after
    )
    ledger = dict(
        debit=actual.debit,
        credit=actual.credit,
        fee=actual.fee,
        slip=actual.slip,
        free=actual.free,
        paid=paid,
        new_rights=new_rights,
        nav_after=nav_after,
        next_nav=next_book.nav,
        revaluation=revaluation,
        over_total=5 * actual.stock > 4 * nav_after,
        over_issues=over_issues,
    )
    return next_book, ledger
