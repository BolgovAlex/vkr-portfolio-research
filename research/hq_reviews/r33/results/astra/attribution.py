"""Разложение изменения стоимости при фиксированных позициях без проведения дневного счета"""
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction

from . import source
from .source import FIRST, LAST, Halt, check, ledger

PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
ZERO = Fraction(0)


@dataclass(frozen=True)
class Segment:
    first: dict
    last: dict
    accruals: dict


def collect(books, symbols, dates, documents):
    stream = iter(documents)
    last_confirmed = None
    accruals = {m:[] for m in books}
    try:
        for row in dates:
            document = next(stream, None)
            check(document is not None, "missing session", "UNKNOWN")
            date = row["date"]
            marks, events = source.current(row, document, symbols)
            if date == FIRST:
                for book in books.values():
                    check(ledger.measure(book.account, marks).nav == book.nav > 0, "opening NAV")
                first = marks
            else:
                pending = {m:source.claims(book, date, events) for m,book in books.items()}
                for m, claims in pending.items():
                    accruals[m].extend(claims)
            last_confirmed = date
        check(last_confirmed == LAST and all(len(items) == 7 for items in accruals.values()), "incomplete window")
        return Segment(first, marks, accruals)
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, OSError) as exc:
        error = Halt(getattr(exc, "reason", str(exc)), getattr(exc, "status", "STOP"))
        error.last_confirmed = last_confirmed
        raise error from exc


def components(book, last, claims, carried):
    # Оценка на границе окна. Каждая сумма находится ровно в одной категории
    state = book.account
    check(len({r.key for r in carried}) == len(carried) and not set(state.paid_rights).intersection(
          r.key for r in carried), "duplicate right")
    released = sum((s.net for s in state.queue if s.release <= LAST), ZERO)
    pending = sum((s.net for s in state.queue if s.release > LAST), ZERO)
    paid = sum((r.amount for r in carried if r.planned <= LAST), ZERO)
    opened = sum((r.amount for r in carried if r.planned > LAST), ZERO)
    repriced = ledger.measure(state, last)
    equity = repriced.equity
    cash = state.cash + released + paid
    close = cash + pending + opened + equity
    check(close == repriced.nav + sum((r.amount for r in claims), ZERO), "double counting")
    return dict(cash_usd=cash, pending_usd=pending, open_rights_usd=opened, equity_usd=equity, end_usd=close)


def timing(book, last, claims):
    initial = book.account.rights
    carried = initial + tuple(claims)
    base = components(book, last, claims, carried)
    # Изолированный тест. Переносим одно старое право за границу, сумму не меняем
    shifted, = [r for r in initial if r.amount > 0 and r.planned <= LAST]
    later = "2020-03-10"
    changed = tuple(replace(r, planned=later) if r.key == shifted.key else r for r in carried)
    alt = components(book, last, claims, changed)
    cash = alt["cash_usd"] - base["cash_usd"]
    opened = alt["open_rights_usd"] - base["open_rights_usd"]
    nav = alt["end_usd"] - base["end_usd"]
    check(-cash == opened == shifted.amount and nav == 0, "payment date invariance")
    return base, dict(model=book.account.model, scope="SYNTHETIC_ISOLATED", security_id=shifted.security_id,
                      origin=shifted.origin, planned=shifted.planned, alternative=later, amount_usd=shifted.amount,
                      cash_delta_usd=cash, open_rights_delta_usd=opened, nav_delta_usd=nav)


def by_issue(book, symbols, segment):
    model = book.account.model
    shares = dict(book.account.positions)
    claims = segment.accruals[model]
    rows = {}
    for sid, ticker in sorted(symbols.items()):
        quantity = shares.get(sid, 0)
        start, end = segment.first[sid], segment.last[sid]
        price = quantity * (end-start)
        events = [r for r in claims if r.security_id == sid]
        rights = sum((r.amount for r in events), ZERO)
        rows[sid] = dict(model=model, security_id=sid, symbol=ticker, shares=quantity,
                         start_price_usd=start, end_price_usd=end, new_events=len(events),
                         price_usd=price, new_rights_usd=rights,
                         total_usd=price+rights, price_return=price/book.nav, rights_return=rights/book.nav,
                         total_return=(price+rights)/book.nav)
    base, shift = timing(book, segment.last, claims)
    price = sum(r["price_usd"] for r in rows.values())
    rights = sum(r["new_rights_usd"] for r in rows.values())
    change = base["end_usd"] - book.nav
    check(price+rights == change and sum(r["total_return"] for r in rows.values()) == change/book.nav,
          "attribution identity")
    summary = dict(model=model, start_usd=book.nav, price_usd=price, new_rights_usd=rights, change_usd=change,
                   **base, simple_return=change/book.nav)
    return rows, summary, shift


def log_bp(ratio, precision=50):
    check(ratio > 0, "log domain")
    with localcontext() as ctx:
        ctx.prec = precision
        ctx.rounding = ROUND_HALF_EVEN
        value = (Decimal(ratio.numerator)/Decimal(ratio.denominator)).ln()*10000
        return value.quantize(Decimal("1e-12"))


def compare(left, right, issues, summaries):
    a, b = summaries[left], summaries[right]
    pair = left+"-"+right
    rows = []
    for sid, x in issues[left].items():
        y = issues[right][sid]
        price = x["price_return"] - y["price_return"]
        rights = x["rights_return"] - y["rights_return"]
        rows.append(dict(pair=pair, kind="ISSUE", security_id=sid, symbol=x["symbol"],
                         price_gap=price, rights_gap=rights, issue_gap=price+rights))
    gap = a["simple_return"] - b["simple_return"]
    check(sum(r["issue_gap"] for r in rows) == gap, "pair decomposition")
    ratio = (a["end_usd"]*b["start_usd"])/(a["start_usd"]*b["end_usd"])
    log = log_bp(ratio)
    check(log == log_bp(ratio, 80), "log precision")
    high = max(rows, key=lambda r:r["issue_gap"])
    low = min(rows, key=lambda r:r["issue_gap"])
    check(high["issue_gap"] > 0 > low["issue_gap"], "signed extremes")
    rows.append(dict(pair=pair, kind="TOTAL", simple_gap=gap, log_gap_bp=format(log, "f"),
                     total_price_gap=sum(r["price_gap"] for r in rows),
                     total_rights_gap=sum(r["rights_gap"] for r in rows),
                     top_positive=high["symbol"], positive_gap=high["issue_gap"],
                     top_negative=low["symbol"], negative_gap=low["issue_gap"]))
    return rows
