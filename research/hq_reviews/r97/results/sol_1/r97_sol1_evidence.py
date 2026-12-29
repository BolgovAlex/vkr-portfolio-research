"""Проверка записей учебного пути и арифметика резерва Sol 1"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


YEARS = ("2019", "2021")
MODELS = ("H", "B", "M")
CODES = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
CENT = 10_000
FEE_PER_CENT = 3
BUY_RATE = CENT + FEE_PER_CENT
START_MICRO = 100_000_000_000


class Refusal(Exception):
    def __init__(self, status: str, key: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.issue = dict(key=key, reason=reason)


def require(condition, key: str, reason: str, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def entry(row, name: str, key: str, *, nullable=False):
    require(isinstance(row, dict), key, "ожидается словарь")
    require(name in row and (nullable or row[name] is not None), f"{key}/{name}",
            "обязательное значение отсутствует", "UNKNOWN")
    return row[name]


def integer(row: dict, name: str, key: str, minimum: int | None = None) -> int:
    value = entry(row, name, key)
    require(type(value) is int and (minimum is None or value >= minimum), f"{key}/{name}", "неверное целое значение")
    return value


def date_value(value, key: str) -> str:
    require(isinstance(value, str), key, "ожидается дата ISO")
    try:
        canonical = date.fromisoformat(value).isoformat()
    except ValueError:
        raise Refusal("STOP", key, "неверная дата") from None
    require(canonical == value, key, "ожидается дата YYYY-MM-DD")
    return value


def date_field(row: dict, name: str, key: str) -> str:
    return date_value(entry(row, name, key), f"{key}/{name}")


def code(row: dict, key: str) -> str:
    sid = entry(row, "security_id", key)
    require(isinstance(sid, str) and sid in CODES, f"{key}/security_id", "выпуск вне учебной описи ZZ")
    return sid


def items(path: dict, name: str, key: str) -> list:
    rows = entry(path, name, key)
    require(isinstance(rows, list), f"{key}/{name}", "ожидается список записей")
    return rows


def initial_date(year: str) -> str:
    return f"{int(year) - 1}-12-31"


@dataclass(frozen=True)
class Header:
    year: str
    model: str
    through: str


def header(path, key: str) -> Header:
    require(entry(path, "synthetic", key) is True, key, "разрешен только учебный путь ZZ")
    year, model = (entry(path, field, key) for field in ("year", "model"))
    require(year in YEARS and model in MODELS, key, "год или модель вне учебного опыта")
    through = date_field(path, "through", key)
    require(through == initial_date(year) or through[:4] == year, key, "граница вне своего календаря")
    return Header(year, model, through)


def price_limit(mark: int, change: int) -> int:
    return 105 * mark // 100 if change > 0 else (95 * mark + 99) // 100


def shifted_price(close: int, change: int) -> int:
    tick = (close + 999) // 1000
    return close + tick if change > 0 else close - tick


@dataclass(frozen=True)
class Packet:
    signal: str
    date: str
    cash: int
    posted: int
    raw_buy_reserve: int
    buy_reserve: int
    buy_paid: int
    unfilled_release: int
    limit_headroom: int
    orders: tuple[dict, ...]

    @property
    def buy_slack(self) -> int:
        return self.buy_reserve - self.buy_paid


@dataclass(frozen=True)
class Book:
    header: Header
    days: dict[str, dict]
    lots: dict[tuple[str, str, str], dict]
    orders: dict[tuple[str, str, str], dict]
    packets: dict[str, Packet]


def read_days(path: dict, ident: Header, label: str) -> dict[str, dict]:
    days = {}
    for row in items(path, "daily", label):
        day = date_field(row, "date", f"{label}/daily")
        key = f"{label}/daily/{day}"
        require(day[:4] == ident.year and day <= ident.through, key, "дата вне подтвержденного префикса")
        require(day not in days, key, "повтор даты закрытия")
        signal = entry(row, "signal", key, nullable=True)
        if signal is not None:
            date_value(signal, f"{key}/signal")
        for field in ("cash_micro", "nav_micro", "paid_micro", "earned_micro", "rights_micro", "fees_micro",
                      "gross_micro", "slip_micro", "reserve_micro"):
            integer(row, field, key, minimum=1 if field == "nav_micro" else 0)
        days[day] = row
    require(days, f"{label}/daily", "нет принятого перехода", "UNKNOWN")
    ordered = dict(sorted(days.items()))
    require(next(reversed(ordered)) == ident.through, f"{label}/through",
            "нет закрытия на заявленной границе", "UNKNOWN")
    previous = initial_date(ident.year)
    for day, row in ordered.items():
        if row["signal"] is not None:
            require(row["signal"] == previous, f"{label}/daily/{day}", "сигнал должен быть предыдущим закрытием")
        previous = day
    return ordered


def keyed(path: dict, label: str, name: str, days: dict) -> dict:
    result = {}
    for row in items(path, name, label):
        day = date_field(row, "date", f"{label}/{name}")
        day_key = f"{label}/{name}/{day}"
        require(day in days, day_key, "дата вне подтвержденных закрытий")
        signal = date_field(row, "signal", day_key)
        require(days[day]["signal"] == signal, day_key, "строка относится к другому сигналу")
        sid = code(row, day_key)
        key = signal, day, sid
        require(key not in result, f"{day_key}/{sid}", "повтор ключа сигнала и выпуска")
        result[key] = row
    return result


def check_lot(row: dict, key: str, nav: int):
    held, target, mark, seen_nav = (integer(row, name, key, 0) for name in ("held", "target", "mark_cents", "nav_micro"))
    require(mark > 0 and seen_nav == nav, key, "неверная отметка или NAV сигнала")
    desired = integer(row, "desired", key)
    require(target - held == desired, key, "желаемая заявка расходится с целью и остатком")
    forced = integer(row, "forced", key, 0)
    require(forced == 0 or forced == 1 and target == 0 and held > 0, key, "неверный признак обязательного выхода")
    raw = entry(row, "capital", key)
    require(isinstance(raw, str), key, "доля капитала должна быть строкой дроби")
    try:
        ratio = Fraction(raw)
    except (ValueError, ZeroDivisionError):
        raise Refusal("STOP", key, "неверная доля капитала") from None
    require(0 < ratio <= 1, key, "доля капитала вне допустимого диапазона")
    integer(row, "submitted", key)
    integer(row, "filled", key)
    return ratio


def check_order(order: dict, row: dict, key: str, changed: bool) -> tuple[int, int, int]:
    size = integer(order, "order_change", key)
    filled = integer(order, "filled", key)
    limit, close, price = (integer(order, name, key, 1) for name in ("limit_cents", "close_cents", "price_cents"))
    fee = integer(order, "fee_micro", key, 0)
    require(size == row["submitted"] and size != 0 and filled == row["filled"], key, "заявка и исполнение расходятся с лотом")
    require(limit == price_limit(row["mark_cents"], size), key, "лимит расходится с отметкой сигнала")
    require(price == (shifted_price(close, size) if changed else close), key, "цена расходится с режимом и отметкой C")
    allowed = price <= limit if size > 0 else price >= limit
    require(filled == (size if allowed else 0), key, "исполнение или отказ не соответствует лимиту")
    require(fee == abs(filled) * price * FEE_PER_CENT, key, "комиссия расходится с исполнением")
    return abs(filled) * price * CENT, fee, filled * (price - close) * CENT


def check_claims(path: dict, label: str, days: dict):
    earned, paid, seen = defaultdict(int), defaultdict(int), set()
    for row in items(path, "claims", label):
        origin = date_field(row, "origin", f"{label}/claims")
        sid = code(row, f"{label}/claims/{origin}")
        key = f"{label}/claims/{origin}/{sid}"
        require(origin in days and (origin, sid) not in seen, key, "повтор права или дата вне префикса")
        seen.add((origin, sid))
        amount = integer(row, "amount_micro", key, 0)
        close = entry(row, "pay_close", key, nullable=True)
        earned[origin] += amount
        if close is not None:
            paid_date = date_value(close, f"{key}/pay_close")
            require(paid_date in days and paid_date >= origin, key, "погашение вне истории права")
            paid[paid_date] += amount
    open_rights = 0
    for day, row in days.items():
        open_rights += earned[day] - paid[day]
        require((row["earned_micro"], row["paid_micro"], row["rights_micro"]) == (earned[day], paid[day], open_rights),
                f"{label}/daily/{day}/claims", "начисления, выплаты или остаток прав расходятся")


def check_packet(label: str, day: str, signal: str, daily: dict, previous: dict | None, stock: dict,
                 lots: dict, orders: dict, changed: bool) -> tuple[Packet, dict, bool]:
    key = f"{label}/packet/{signal}/{day}"
    require(lots, key, "нет ключей решения", "UNKNOWN")
    require(orders.keys() <= lots.keys(), key, "есть заявка без соответствующего ключа решения")
    posted = previous["paid_micro"] if previous is not None else 0
    available = previous["cash_micro"] - posted if previous is not None else START_MICRO
    nav = previous["nav_micro"] if previous is not None else START_MICRO
    require(available >= 0, key, "выплата на сигнале превышает закрытую кассу")
    capitals = {check_lot(row, f"{key}/{sid}", nav) for sid, row in lots.items()}
    require(len(capitals) == 1, key, "расходятся доли капитала одного решения")
    require({sid: row["held"] for sid, row in lots.items() if row["held"]} == stock, key,
            "входящие количества расходятся с предыдущими исполнениями")
    raw = sum(row["desired"] * price_limit(row["mark_cents"], row["desired"]) * BUY_RATE
              for row in lots.values() if row["desired"] > 0)
    reserve = buy_paid = gross = fees = slip = unfilled_release = headroom = 0
    next_stock, forced_refusal = {}, False
    for sid, row in lots.items():
        item = f"{key}/{sid}"
        desired, sent, fill = (row[name] for name in ("desired", "submitted", "filled"))
        expected = desired * available // raw if desired > 0 and raw > available else desired
        require(sent == expected, item, "подача расходится с кассовой отсечкой на сигнале")
        order = orders.get(sid)
        if sent:
            require(order is not None, item, "нет записи поданной заявки", "UNKNOWN")
            order_gross, fee, slip_part = check_order(order, row, item, changed)
            gross += order_gross
            fees += fee
            slip += slip_part
            if sent > 0:
                limit, price = order["limit_cents"], order["price_cents"]
                reserve += sent * limit * BUY_RATE
                buy_paid += order_gross + fee
                unfilled_release += (sent - fill) * limit * BUY_RATE
                headroom += fill * (limit - price) * BUY_RATE
        else:
            require(order is None and fill == 0, item, "заявка или исполнение при нулевой подаче")
        qty = row["held"] + fill
        require(qty >= 0, item, "продажа превышает входящий остаток")
        if qty:
            next_stock[sid] = qty
        forced_refusal |= bool(row["forced"] and fill == 0)
    require((daily["reserve_micro"], daily["gross_micro"], daily["fees_micro"], daily["slip_micro"])
            == (reserve, gross, fees, slip), key, "денежные итоги расходятся с записью закрытия")
    require(0 <= buy_paid <= reserve <= available and reserve - buy_paid == unfilled_release + headroom, key,
            "не выполнена денежная граница резерва")
    packet = Packet(signal, day, available, posted, raw, reserve, buy_paid, unfilled_release, headroom, tuple(orders.values()))
    return packet, next_stock, forced_refusal


def read_book(path: dict, *, label: str, changed: bool) -> Book:
    ident = header(path, label)
    days = read_days(path, ident, label)
    lots, orders = (keyed(path, label, name, days) for name in ("lots", "orders"))
    check_claims(path, label, days)
    by_day, orders_by_day = defaultdict(dict), defaultdict(dict)
    for (_, day, sid), row in lots.items():
        by_day[day][sid] = row
    for (_, day, sid), row in orders.items():
        orders_by_day[day][sid] = row
    packets, stock, previous, blocked = {}, {}, None, False
    for day, daily in days.items():
        if daily["signal"] is None:
            require(all(daily[field] == 0 for field in ("reserve_micro", "fees_micro", "gross_micro", "slip_micro")),
                    f"{label}/daily/{day}", "денежные операции вне сессии подачи")
        else:
            require(not blocked, f"{label}/daily/{day}", "новое решение после отказа обязательного выхода")
            packets[day], stock, blocked = check_packet(label, day, daily["signal"], daily, previous, stock,
                                                       by_day[day], orders_by_day[day], changed)
        previous = daily
    return Book(ident, days, lots, orders, packets)
