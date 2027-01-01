"""Чувствительность заключительной оценки M03 R2"""

from fractions import Fraction
from itertools import product

from r180 import feed

CUT_KEYS = ("a", "b", "c", "diagonal")


def _terminal_shares(book):
    last = book.decisions.get(max(book.decisions, default=""), {})
    after = last.get("after_trade")
    if not isinstance(after, dict) or after.get("execution_session") != book.end.date:
        return None, "TERMINAL_EXECUTION_UNVERIFIED"
    positions = after.get("positions")
    if not isinstance(positions, dict):
        return None, "TERMINAL_POSITIONS_UNVERIFIED"
    try:
        quantities = {name: Fraction(value) for name, value in positions.items()}
        reported_nav = Fraction(after["nav_usd"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None, "TERMINAL_POSITIONS_UNVERIFIED"
    if any(q < 0 or q.denominator != 1 for q in quantities.values()):
        return None, "TERMINAL_POSITIONS_UNVERIFIED"
    if any(name != feed.ISRG and q for name, q in quantities.items()):
        return None, "OTHER_TERMINAL_POSITIONS"
    feed.require(reported_nav == book.end.nav, "NAV после исполнения")
    shares = quantities.get(feed.ISRG, Fraction(0))
    if shares:
        evidence = book.evidence
        if evidence.get("security_id") != feed.ISRG or evidence.get("last_added_close") != book.end.date:
            return None, "ISRG_MARK_UNVERIFIED"
        try:
            mark = Fraction(evidence["last_added_close_usd"])
        except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
            return None, "ISRG_MARK_UNVERIFIED"
        feed.require(mark > 0 and shares * mark == book.end.equity, "Оценка ISRG")
    else:
        feed.require(book.end.equity == 0, "Оценка счета без акций")
    return int(shares), None


def _bounds(points):
    minimum = min(points, key=points.__getitem__)
    maximum = max(points, key=points.__getitem__)
    return dict(
        minimum_usd=feed.fmt(points[minimum], 6),
        maximum_usd=feed.fmt(points[maximum], 6),
        minimum_vertex=list(minimum),
        maximum_vertex=list(maximum),
    )


def _interval(lower, upper, lower_closed, upper_closed):
    return dict(
        lower=feed.exact(lower), upper=feed.exact(upper),
        lower_closed=lower_closed, upper_closed=upper_closed,
    )


def _cut(start, slope):
    root = -start / slope if slope else None
    strict = dict(H=None, M=None)
    if root is not None and 0 <= root <= 1:
        kind = "POINT"
        lower, upper = ("M", "H") if slope > 0 else ("H", "M")
        if root > 0:
            strict[lower] = _interval(0, root, True, False)
        if root < 1:
            strict[upper] = _interval(root, 1, False, True)
    elif start == 0 and slope == 0:
        kind = "ALL"
    else:
        kind = "NONE"
        strict["H" if start > 0 else "M"] = _interval(0, 1, True, True)
    return dict(
        kind=kind,
        root=feed.exact(root) if kind == "POINT" else None,
        value_at_0_usd=feed.fmt(start, 6),
        value_at_1_usd=feed.fmt(start + slope, 6),
        strict=strict,
    )


def _square(cash, receivables, isrg):
    points = {
        (x, c): cash + x * receivables + c * isrg
        for x, c in product((0, 1), repeat=2)
    }
    boundary = set()
    for edge in (0, 1):
        if isrg:
            c = -(cash + edge * receivables) / isrg
            if 0 <= c <= 1:
                boundary.add((edge, c))
        if receivables:
            x = -(cash + edge * isrg) / receivables
            if 0 <= x <= 1:
                boundary.add((x, edge))
    if cash == receivables == isrg == 0:
        kind = "ALL"
    else:
        kind = ("NONE", "POINT", "SEGMENT")[len(boundary)]

    line = None
    if receivables or isrg:
        variable, indexed_by, coefficient, other = (
            ("x", "c", receivables, isrg)
            if receivables else ("c", "x", isrg, receivables)
        )
        line = dict(
            variable=variable,
            indexed_by=indexed_by,
            intercept=feed.exact(-cash / coefficient),
            slope=feed.exact(-other / coefficient),
            H="GREATER" if coefficient > 0 else "LESS",
            M="LESS" if coefficient > 0 else "GREATER",
        )

    return dict(
        **_bounds(points),
        equality=dict(
            kind=kind,
            points=[[feed.exact(x), feed.exact(c)] for x, c in sorted(boundary)],
            line=line,
        ),
        strict_possible=dict(H=max(points.values()) > 0, M=min(points.values()) < 0),
    )


def region(p):
    """Точный диапазон H минус M при общих коэффициентах признания"""
    feed.require(isinstance(p, feed.Pair), "Пара книг")
    h, m = p.h.end, p.m.end
    feed.require(h.date == m.date == feed.END, "Конечная дата")
    full, cash = h.nav - m.nav, h.cash - m.cash
    base = dict(date=h.date, full_usd=feed.fmt(full, 6), cash_usd=feed.fmt(cash, 6))
    holdings = {}
    for book in (p.h, p.m):
        shares, reason = _terminal_shares(book)
        if reason is not None:
            return dict(
                **base, status="UNKNOWN", reason=reason, book=book.key,
                minimum_usd=None, maximum_usd=None, vertices=[],
                cuts=dict.fromkeys(CUT_KEYS), square=None,
            )
        holdings[book.key] = shares

    vertices = []
    points = {}
    for weights in product((0, 1), repeat=3):
        a, b, c = weights
        h_value = h.cash + a * h.sales + b * h.rights + c * h.equity
        m_value = m.cash + a * m.sales + b * m.rights + c * m.equity
        points[weights] = h_value - m_value
        vertices.append(dict(
            weights=list(weights),
            h_usd=feed.fmt(h_value, 6), m_usd=feed.fmt(m_value, 6),
            gap_usd=feed.fmt(points[weights], 6),
        ))

    feed.require(points[1, 1, 1] == full, "Полная оценка")
    sales, rights, isrg = h.sales - m.sales, h.rights - m.rights, h.equity - m.equity
    receivables = sales + rights
    return dict(
        **base, **_bounds(points), status="OK", vertices=vertices,
        isrg_shares=holdings,
        coefficients_usd={
            key: feed.fmt(value, 6)
            for key, value in dict(cash=cash, sales=sales, rights=rights, isrg=isrg).items()
        },
        cuts=dict(
            a=_cut(cash + rights + isrg, sales),
            b=_cut(cash + sales + isrg, rights),
            c=_cut(cash + receivables, isrg),
            diagonal=_cut(cash, receivables + isrg),
        ),
        square=_square(cash, receivables, isrg),
    )


def study():
    return dict(cases=[dict(pair=p.key, result=region(p)) for p in feed.cases()])
