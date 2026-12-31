"""Открытая сводка принятых переходов R133"""

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from math import expm1, fsum, log

from r133 import feed
from r133.results.sol_2.replay import WalkStop, check_order


@dataclass(frozen=True)
class Month:
    day: str
    end: str
    ready: bool
    active: bool
    status: str
    missing: bool
    nav_in: float
    nav: float
    cash: float
    fee_usd: float
    turnover: float
    buy_usd: float
    sell_usd: float
    exit_usd: float
    exits: int
    money_error_usd: float


def measure(job, order, before, closed, prior_cash):
    """Сохранить только измерения по счету для агрегирования"""
    buy, sell, e, fee = check_order(job, order, before)
    nav = before["nav"]
    cash_error = max(
        abs(fsum((prior_cash, nav * sell, -nav * buy, -nav * fee, -closed["cash"]))),
        abs(fsum((nav, -prior_cash, -(nav * fsum(before["positions"].values()))))),
        abs(fsum((closed["cash"], closed["nav"] * fsum(closed["positions"].values()), -closed["nav"]))),
    )
    reused = set(job["links"].values())
    exits = sum(q > 0 for key, q in before["positions"].items() if key not in reused)
    return Month(
        job["day"], job["end"], job["ready"], any(x > 0 for x in order["x"]), closed["status"],
        closed["missing_weight"] > 0, nav, closed["nav"], closed["cash"], nav * closed["fee"], closed["turnover"],
        nav * buy, nav * sell, nav * e, exits, cash_error,
    )


def drawdown(rows):
    if not rows:
        return None, None, None
    peak = rows[0].nav_in
    peak_day = rows[0].day
    best, high, low = 0.0, peak_day, peak_day
    for row in rows:
        if row.nav > peak:
            peak, peak_day = row.nav, row.end
        loss = 1 - row.nav / peak
        if loss > best:
            best, high, low = loss, peak_day, row.end
    return best, high, low


def period(rows):
    n = len(rows)
    start, end = (rows[0].day, rows[-1].end) if n else (None, None)
    a, b = (rows[0].nav_in, rows[-1].nav) if n else (None, None)
    loss, peak, trough = drawdown(rows)
    candidate_years = Counter(row.end[:4] for row in rows)
    growth = b / a - 1 if a is not None and b is not None else None
    cagr = expm1(log(b / a) * 12 / n) if a is not None and b is not None else None
    return dict(
        start=start, end=end, months=n, full_calendar_years=sum(count == 12 for count in candidate_years.values()),
        ready_months=sum(row.ready for row in rows), cash_rule_months=sum(not row.ready for row in rows),
        active_months=sum(row.active for row in rows), cash_months=sum(not row.active for row in rows),
        strict_months=sum(row.status == "STRICT" for row in rows), flat_months=sum(row.status == "FLAT" for row in rows),
        substitutions=sum(row.missing for row in rows), nav_open_usd=a, nav_usd=b,
        closing_cash_usd=rows[-1].cash if n else None,
        growth=growth, cagr=cagr,
        max_drawdown=loss, drawdown_peak=peak, drawdown_trough=trough,
        fees_usd=fsum(row.fee_usd for row in rows), turnover=fsum(row.turnover for row in rows),
        buy_usd=fsum(row.buy_usd for row in rows), sell_usd=fsum(row.sell_usd for row in rows),
        exit_usd=fsum(row.exit_usd for row in rows), exits=sum(row.exits for row in rows),
    )


def annually(by_book) -> Iterator[dict]:
    years = dict.fromkeys(day[:4] for day in feed.CALENDAR[1:])
    for book in feed.BOOKS:
        accepted = by_book[book]
        lifetime = []
        for year in years:
            rows = [row for row in accepted if row.end.startswith(year)]
            lifetime.extend(row.fee_usd for row in rows)
            a = period(rows)
            complete = len(rows) == 12
            status = rows[-1].status if complete else "UNKNOWN"
            yield dict(
                year=int(year), book=book, status=status, start=a["start"], end=a["end"], months=a["months"],
                strict_months=a["strict_months"], flat_months=a["flat_months"],
                ready_months=a["ready_months"], cash_rule_months=a["cash_rule_months"],
                active_months=a["active_months"], cash_months=a["cash_months"],
                substitutions=a["substitutions"],
                first_missing_end=next((row.end for row in rows if row.missing), None),
                nav_open_usd=a["nav_open_usd"] if complete else None, nav_usd=a["nav_usd"] if complete else None,
                annual_return=a["growth"] if complete else None, max_drawdown=a["max_drawdown"] if complete else None,
                drawdown_peak=a["drawdown_peak"] if complete else None,
                drawdown_trough=a["drawdown_trough"] if complete else None,
                fees_usd=a["fees_usd"] if complete else None, cumulative_fees_usd=fsum(lifetime) if complete else None,
                exit_usd=a["exit_usd"] if complete else None,
            )


def horizon(by_book, length, phase):
    books = {book: period(rows[:length]) for book, rows in by_book.items()}
    edge = books[feed.BOOKS[0]]["end"]
    return dict(months=length, end=edge, status=phase if length else "UNKNOWN", books=books)


def _continuity(previous, prefix_end, before, day, end):
    if previous is None:
        return
    if day != prefix_end:
        raise WalkStop(day, end, "CARRY", "DAY_GAP")
    for book in feed.BOOKS:
        prior = before[book]
        last = previous[book]
        if (prior["nav"], prior["positions"], prior["prior"]) != (last["nav"], last["positions"], last["status"]):
            raise WalkStop(day, end, "CARRY", "STATE_MISMATCH", book)


def collect(rows) -> tuple[dict, list[dict], list[dict]]:
    """Дать открытую сводку и сохранить закрытый префикс при STOP"""
    by_book = {book: [] for book in feed.BOOKS}
    signal_rows, phases = {}, []
    previous, prefix_end = None, None
    cross_year = 0
    stop = None
    try:
        for job, orders, _, before, closed in rows:
            day, end = job["day"], job["end"]
            _continuity(previous, prefix_end, before, day, end)
            for book in feed.BOOKS:
                signal_rows[day, book] = dict(
                    day=day, book=book, ready=int(job["ready"]), eligible=len(job["keys"]),
                    positive=sum(x > 0 for x in orders[book]["x"]), prior=before[book]["prior"],
                )
            if closed is None:
                break
            cross_year += int(previous is not None and day[:4] != end[:4])
            for book in feed.BOOKS:
                prior_cash = previous[book]["cash"] if previous is not None else before[book]["nav"]
                row = measure(job, orders[book], before[book], closed[book], prior_cash)
                by_book[book].append(row)
                phases.append(dict(day=day, end=end, book=book, ready=str(row.ready), prior=before[book]["prior"],
                                   status=row.status, missing=int(row.missing)))
            previous, prefix_end = closed, end
    except WalkStop as error:
        stop = error.public()

    signals = [signal_rows.get((day, book), dict(day=day, book=book, ready=None, eligible=None, positive=None, prior=None))
               for day in feed.DAYS for book in feed.BOOKS]
    length = len(by_book[feed.BOOKS[0]])
    strict = min(sum(row.status == "STRICT" for row in rows) for rows in by_book.values())
    first_missing = {}
    for book, rows in by_book.items():
        first = next((row for row in rows if row.missing), None)
        first_missing[book] = (
            dict(day=first.day, end=first.end, status="UNKNOWN", reason="MISSING_POSITIVE_RETURN")
            if first else None
        )
    result = dict(
        status="STOP" if stop else "OK_CONDITIONAL", stop=stop,
        strict=horizon(by_book, strict, "STRICT"),
        flat=horizon(by_book, length, "FLAT" if length > strict else "STRICT"),
        first_missing=first_missing, years=sorted(annually(by_book), key=lambda r: (r["year"], feed.BOOKS.index(r["book"]))),
        audit=dict(
            calendar_signals=len(feed.DAYS), reproduced_signals=length,
            year_handoffs=cross_year, book_year_handoffs=cross_year * len(feed.BOOKS),
            max_money_error_usd=max((row.money_error_usd for book in by_book.values() for row in book), default=None),
        ),
        historical_availability="UNKNOWN", execution="STOP", wide_market_years=0,
    )
    return result, signals, phases
