"""Точные проверки цены последней акции и кассы на известном префиксе"""

from dataclasses import dataclass

from archive import Book, Order, Packet


@dataclass(frozen=True, slots=True)
class Level:
    capacity: int | None
    step: int | None
    last_index: int | None
    last_price: int | None
    expense: int | None
    issues: tuple[str, ...]


def depth_check(order, depth):
    q, price, limit = order.qty, order.price_cents, order.limit_cents
    if depth < 0:
        raise ValueError("Отрицательная глубина")
    if q is None or price is None:
        return Level(None, None, None, None, None, ("ORDER_FIELD_UNKNOWN",))

    sign = 1 if q > 0 else -1
    n = abs(q)
    k = (100 * depth) // price
    step = (price + 9_999) // 10_000
    if k == 0:
        problems = ("ZERO_LEVEL_CAPACITY",)
        if limit is None:
            problems += ("ORDER_FIELD_UNKNOWN",)
        return Level(k, step, None, None, None, problems)

    last_index = (n - 1) // k
    last_price = price + sign * last_index * step
    problems = []
    if last_price < 1:
        problems.append("POSITIVE_PRICE")
    if limit is None:
        problems.append("ORDER_FIELD_UNKNOWN")
    elif sign * (limit - last_price) < 0:
        problems.append("LIMIT_BUY" if sign == 1 else "LIMIT_SELL")
    if problems:
        return Level(k, step, last_index, last_price, None, tuple(problems))
    a, remainder = divmod(n, k)
    expense = step * (k * a * (a - 1) // 2 + a * remainder) * (10_000 + 3 * sign)
    return Level(k, step, last_index, last_price, expense, ())


@dataclass(frozen=True, slots=True)
class Cash:
    available: int | None
    reserve: int | None
    prior_buy: int | None
    prior_sell: int | None

    @property
    def slack(self):
        if None in (self.available, self.reserve, self.prior_buy, self.prior_sell):
            return None
        return self.available - self.reserve - self.prior_buy - self.prior_sell


@dataclass(frozen=True, slots=True)
class Issue:
    date: str
    model: str
    month: int
    phase: str
    kind: str
    order: Order | None = None
    level: Level | None = None
    cash: Cash | None = None

    @property
    def status(self):
        return "UNKNOWN" if self.kind.endswith("_UNKNOWN") else "FAIL"

    @property
    def unit(self):
        if self.cash is not None:
            return "micro_USD"
        if self.kind == "ZERO_LEVEL_CAPACITY":
            return "shares_per_level"
        return "cents" if self.status == "FAIL" else None

    def margin(self, level=None, cash=None):
        if self.cash is not None:
            return (self.cash if cash is None else cash).slack
        level = self.level if level is None else level
        if self.kind == "ZERO_LEVEL_CAPACITY":
            return level.capacity - 1
        if self.kind == "POSITIVE_PRICE":
            return level.last_price - 1
        if self.kind == "LIMIT_BUY":
            return self.order.limit_cents - level.last_price
        if self.kind == "LIMIT_SELL":
            return level.last_price - self.order.limit_cents
        return None

    def label(self):
        fields = [self.date, self.model, self.phase, self.kind]
        if self.order is not None:
            fields.append(self.order.security_id)
        return ":".join(fields)


@dataclass(frozen=True, slots=True)
class Check:
    issues: tuple[Issue, ...]
    cash: dict[tuple[str, int], Cash]

    @property
    def status(self):
        if not self.issues:
            return "PASS"
        return "FAIL" if any(issue.status == "FAIL" for issue in self.issues) else "UNKNOWN"

    @property
    def date(self):
        return self.issues[0].date if self.issues else None

    @property
    def reason(self):
        return "|".join(issue.label() for issue in self.issues)


def check_cash(packet, buy, sell, cleared):
    if not cleared:
        return Cash(packet.cash, packet.reserve, None, None), "PRIOR_SETTLEMENT_UNKNOWN"
    cash = Cash(packet.cash, packet.reserve, buy, sell)
    if cash.slack is None:
        return cash, "SIGNAL_VALUE_UNKNOWN"
    return cash, "RESERVE" if cash.slack < 0 else None


def check_execution(book, packet, x, y):
    buy = sell = 0
    issues = []
    for order in packet.recorded:
        purchase = order.submitted > 0
        level = depth_check(order, x if purchase else y)
        if level.issues:
            issues.extend(
                Issue(packet.execution, book.model, packet.month, "EXECUTION", kind, order, level)
                for kind in level.issues
            )
        elif purchase:
            buy += level.expense
        else:
            sell += level.expense
    if issues:
        return tuple(issues), None, None
    return (), buy, sell


def check_book(book: Book, x: int, y: int) -> Check:
    prefix = []
    cash_checks = {}
    prior_buy = prior_sell = 0
    issues = ()
    for packet in book.packets:
        if issues:
            if issues[0].date == packet.signal:
                cash = Cash(packet.cash, packet.reserve, None, None)
                issues += (Issue(packet.signal, book.model, packet.month, "SIGNAL",
                                 "PRIOR_EXECUTION_UNKNOWN", cash=cash),)
            break
        cleared = packet.prior_status == "PASS" and all(old.cleared_before(packet.signal) for old in prefix)
        reserve, reason = check_cash(packet, prior_buy, prior_sell, cleared)
        cash_checks[book.model, packet.month] = reserve
        if reason is not None:
            issues = (Issue(packet.signal, book.model, packet.month, "SIGNAL", reason, cash=reserve),)
            break

        issues, buy, sell = check_execution(book, packet, x, y)
        if not issues:
            prior_buy += buy
            prior_sell += sell
            prefix.append(packet)
    return Check(issues, cash_checks)


def check_group(books, x, y):
    checks = [check_book(book, x, y) for book in books]
    first = min((check.date for check in checks if check.date is not None), default=None)
    issues = tuple(
        issue for check in checks if check.date == first for issue in check.issues
    )
    cash = {key: value for check in checks for key, value in check.cash.items()}
    return Check(issues, cash)


def first_diagonal(book, upper):
    """Целочисленная граница подтвержденного PASS и ее непосредственный предшественник"""
    ceiling = check_book(book, upper, upper)
    if ceiling.status != "PASS":
        return None, ceiling
    lo, hi = 0, upper
    while lo < hi:
        mid = (lo + hi) // 2
        if check_book(book, mid, mid).status == "PASS":
            hi = mid
        else:
            lo = mid + 1
    below = check_book(book, lo - 1, lo - 1) if lo else Check((), {})
    return lo, below
