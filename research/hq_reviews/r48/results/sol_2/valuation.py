"""Переоценка фиксированных пакетов после определения целых количеств."""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction

from research.hq_reviews.r48.results.sol_2.sizing import (
    CENT, FEE_PER_CENT, HQ, MODELS, PAYOUTS, START, VALUATION, index, micro,
)


FIRST_SIGNAL = "2019-12-31"
SECOND_SIGNAL = "2020-01-31"
LAST = "2020-02-03"
ARCHIVE = f"{HQ}/r21/results/sol_2/output/expected_daily.csv"
ORDERS = f"{HQ}/r20/prefix/archive_orders.csv"
FILLS = f"{HQ}/r21/results/terra_a/fills.csv"
RECEIPTS = f"{HQ}/r47/results/sol_3/output/receipts.csv"
CLOSES = (
    f"{HQ}/r21/market/2019-12-31/closes.csv",
    f"{HQ}/r21/market/2020-01-31/closes.csv",
)


@dataclass(frozen=True)
class ArchiveDay:
    date: str
    cash: int
    sales_due: int
    rights: int
    equity: int
    nav: int
    largest: int
    issuer: str


@dataclass(frozen=True)
class Book:
    archive: tuple[ArchiveDay, ...]
    payout_shift: dict[str, tuple[int, ...]]
    second_gross: int
    buy_prices: tuple[int, ...]
    final_positions: dict[str, int]


def _largest(values):
    maximum = max(values.values(), default=0)
    return maximum, "|".join(sorted(sid for sid, v in values.items() if v == maximum)) if maximum else "NONE"


def _order_inputs(source):
    fields = ("model", "signal", "execution", "security_id")
    orders = index(source.rows(ORDERS), fields)
    fills = index(source.rows(FILLS), fields)
    if orders.keys() != fills.keys() or len(orders) != 67 or any(key[2] > LAST for key in orders):
        raise ValueError("archive order/fill coverage differs")
    inputs = []
    for key, row in sorted(orders.items()):
        fill = fills[key]
        quantity = int(row["signed_order"])
        if quantity != int(fill["archived_fill"]):
            raise ValueError(f"archive quantity differs: {key}")
        price = Fraction(fill["fill_price_usd"])
        inputs.append((key, quantity, price))
    return inputs


def valuation(source, sizing):
    """Читать только после завершения распределения заявок по кассе."""
    orders = _order_inputs(source)
    raw_prices = index(source.rows(VALUATION), ("model", "security_id"))
    close_rows = [row for path in CLOSES for row in source.rows(path)]
    if any(row["date"] > LAST for row in close_rows):
        raise ValueError("close outside the R48 window")
    closes = {key: micro(row["close_usd"]) for key, row in index(close_rows, ("date", "security_id")).items()}
    reference = index(source.rows(ARCHIVE), ("book", "date"))
    receipts = index(
        [row for row in source.rows(RECEIPTS) if row["payout"] in PAYOUTS and row["date"] <= LAST],
        ("model", "payout", "date"),
    )
    dates = tuple(sorted({day for _, day in reference}))
    if len(dates) != 23 or (dates[0], dates[-1]) != (FIRST_SIGNAL, LAST):
        raise ValueError("archive session coverage differs")

    books = {}
    second_buy_quantities = {}
    for model in MODELS:
        first, final = Counter(), Counter()
        second_gross = first_gross = 0
        for (book, signal, _, sid), quantity, price in orders:
            if book != model:
                continue
            if signal == FIRST_SIGNAL:
                first[sid] += quantity
                first_gross += micro(quantity * price)
            elif signal == SECOND_SIGNAL:
                final[sid] += quantity
                second_gross += micro(abs(quantity) * price)
                if quantity > 0:
                    second_buy_quantities[model, sid] = quantity
                    declared = int(raw_prices[model, sid]["close_cents"]) * CENT
                    if declared != micro(price) or declared != closes[LAST, sid]:
                        raise ValueError(f"valuation differs from the accepted buy: {model} {sid}")
            else:
                raise ValueError(f"unlisted signal: {signal}")
        final.update(first)
        if min(final.values()) < 0 or first_gross != sizing.initial_gross[model]:
            raise ValueError(f"archive holdings or first expenditure differ: {model}")

        days = []
        payout_shift = {payout: [] for payout in PAYOUTS}
        for day in dates:
            orig = reference[model, day]
            cash, sales, rights, equity, nav = (
                micro(orig[f"archive_{field}_usd"]) for field in ("settled", "unsettled", "rights", "equity", "nav")
            )
            held = {} if day == FIRST_SIGNAL else final if day == LAST else first
            marked = {sid: q * closes[day, sid] for sid, q in held.items() if q}
            largest, issuer = _largest(marked)
            if sum(marked.values()) != equity or cash + sales + rights + equity != nav:
                raise ValueError(f"archive valuation differs: {model} {day}")

            plan = receipts[model, "PLAN", day]
            if micro(plan["open_usd"]) != rights:
                raise ValueError(f"archive rights differ: {model} {day}")
            for payout in PAYOUTS:
                row = receipts[model, payout, day]
                delta = micro(row["available_next_usd"]) - micro(plan["available_next_usd"])
                if delta + micro(row["open_usd"]) - rights != 0:
                    raise ValueError(f"dividend shift does not preserve NAV: {model} {payout} {day}")
                payout_shift[payout].append(delta)
            days.append(ArchiveDay(day, cash, sales, rights, equity, nav, largest, issuer))

        buy_prices = tuple(int(raw_prices[model, sid]["close_cents"]) for sid, _, _ in sizing.orders[model])
        marked_final = {sid: q * closes[LAST, sid] for sid, q in final.items() if q}
        books[model] = Book(tuple(days), {k: tuple(v) for k, v in payout_shift.items()},
                            second_gross, buy_prices, marked_final)
    demand = {(model, sid): q for model, packet in sizing.orders.items() for sid, q, _ in packet}
    if second_buy_quantities != demand or demand.keys() != raw_prices.keys():
        raise ValueError("buy quantities or marks do not cover the archive orders")
    return books


@dataclass(frozen=True)
class Cut:
    shares: int
    gross: int
    fee: int
    largest: int
    issuer: str


def cut(book, orders, quantities):
    if len(orders) != len(quantities) or any(not 0 <= selected <= q for (_, q, _), selected in zip(orders, quantities)):
        raise ValueError("invalid quantities for valuation")
    changes = tuple(q - selected for (_, q, _), selected in zip(orders, quantities))
    cents = sum(n * close for n, close in zip(changes, book.buy_prices))
    marked = book.final_positions.copy()
    for (sid, _, _), removed, close in zip(orders, changes, book.buy_prices):
        marked[sid] -= removed * close * CENT
    largest, issuer = _largest(marked)
    return Cut(sum(changes), cents * CENT, cents * FEE_PER_CENT, largest, issuer)


@dataclass(frozen=True)
class Day:
    date: str
    cash: int
    sales_due: int
    rights: int
    equity: int
    nav: int
    largest: int
    issuer: str


def day_values(book, index, extra_cost, payout, removed):
    base = book.archive[index]
    delta = 0 if index == 0 else extra_cost
    paid = book.payout_shift[payout][index]
    cash = base.cash - delta + paid
    rights = base.rights - paid
    equity, largest, issuer = base.equity, base.largest, base.issuer
    saved_fee = 0
    if index == len(book.archive) - 1:
        cash += removed.gross + removed.fee
        equity -= removed.gross
        largest, issuer = removed.largest, removed.issuer
        saved_fee = removed.fee
    nav = cash + base.sales_due + rights + equity
    if nav != base.nav - delta + saved_fee:
        raise ValueError(f"NAV bridge differs: {base.date}")
    return Day(base.date, cash, base.sales_due, rights, equity, nav, largest, issuer)


@dataclass(frozen=True)
class Risk:
    peak: int = START
    peak_day: int = 0
    loss: int = 0
    denominator: int = START
    top: int = 0
    bottom: int = 0
    slack80: int = 10 * START
    day80: int = 0
    slack10: int = 10 * START
    day10: int = 0
    issuer10: str = "NONE"
    violations80: int = 0
    violations10: int = 0

    def advance(self, i, nav, equity, largest, issuer):
        """Запасы в десятых микродоллара, флаги нарушения по индексам закрытий."""
        loss, denom, top, bottom = self.loss, self.denominator, self.top, self.bottom
        gap = self.peak - nav
        if gap * denom > loss * self.peak:
            loss, denom, top, bottom = gap, self.peak, self.peak_day, i
        peak, peak_day = (nav, i) if nav > self.peak else (self.peak, self.peak_day)

        slack80, slack10 = 8 * nav - 10 * equity, nav - 10 * largest
        min80, day80 = (slack80, i) if slack80 < self.slack80 else (self.slack80, self.day80)
        min10, day10, issuer10 = (
            (slack10, i, issuer) if slack10 < self.slack10 else (self.slack10, self.day10, self.issuer10)
        )
        return Risk(
            peak=peak, peak_day=peak_day, loss=loss, denominator=denom, top=top, bottom=bottom,
            slack80=min80, day80=day80, slack10=min10, day10=day10, issuer10=issuer10,
            violations80=self.violations80 | ((1 << i) if slack80 < 0 else 0),
            violations10=self.violations10 | ((1 << i) if slack10 < 0 else 0),
        )


def prefix_risk(book, extra):
    result = Risk()
    for i, day in enumerate(book.archive[:-1]):
        nav = day.nav - (extra if i else 0)
        result = result.advance(i, nav, day.equity, day.largest, day.issuer)
    return result
