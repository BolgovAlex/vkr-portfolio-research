"""Связь наблюдавшихся заявок, сессий и исполнений внутри версии"""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from api import within


MODELS = ("H", "B", "M")
YEARS = (2019, 2020, 2021)
END = "2021-12-31"
HEADERS = {
    "r68_batches": "model,signal,execution,lines",
    "r68_orders": "model,signal,execution,issue,held,sent,filled,limit_cents,close_cents,required_exit",
    "r70_daily": "year,model,date,position_count",
    "r70_fills": "year,model,date,ordinal,issue,field_3,field_4",
    "r70_orders": "year,model,date,ordinal,issue,field_2,field_3",
    "r70_signals": "year,model,signal",
    "session": "issue,date,paths,reason,old_1,old_2,main,cta_first,segment_start,first_unknown,split,after,rate,due,corrected",
    "signal_support": "version,year,signal,issue,model,qty,limit_cents,ordinal,rows,status,reason,mark_cents,compatibility",
}


@dataclass(frozen=True)
class Order:
    version: str
    year: int
    model: str
    signal: str
    execution: str | None
    issue: int
    sent: int
    limit: Fraction
    required_exit: bool | None
    filled: int | None
    archive_close: Fraction | None
    fill_status: str
    linkage: str
    order_ordinal: int | None = None
    fill_ordinal: int | None = None

    @property
    def book(self):
        return self.year, self.model

    @property
    def support_key(self):
        return self.version, self.year, self.model, self.signal, self.issue


def _read(folder, name):
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != HEADERS[name].split(","):
            raise ValueError(f"STOP: заголовок {name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки {name} {reader.line_num}")
            yield row


def integer(raw, field, minimum=None):
    try:
        value = int(raw[field])
    except ValueError as error:
        raise ValueError(f"STOP: неверное целое {field}") from error
    if minimum is not None and value < minimum:
        raise ValueError(f"STOP: недопустимое значение {field}")
    return value


def price(raw, field, blank=False):
    if blank and raw[field] == "":
        return None
    try:
        value = Fraction(raw[field])
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"STOP: неверное число {field}") from error
    if value <= 0:
        raise ValueError(f"STOP: {field} должно быть положительным")
    return value


def day(value):
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError("STOP: неверная календарная дата") from error
    if parsed.isoformat() != value or value > END:
        raise ValueError("STOP: дата вне формата или допуска")
    return value


def _model(value):
    if value not in MODELS:
        raise ValueError("STOP: неизвестная модель")
    return value


def _book(raw):
    year, model = integer(raw, "year"), _model(raw["model"])
    if year not in YEARS:
        raise ValueError("STOP: неизвестная годовая книга")
    return year, model


def _insert(table, key, value, name):
    if key in table:
        raise ValueError(f"STOP: повтор ключа {name} {key}")
    table[key] = value


def _r68(batches, rows):
    plans, seen, size = {}, set(), Counter()
    for r in batches:
        model, signal, execution = _model(r["model"]), day(r["signal"]), day(r["execution"])
        if not signal < execution or not execution.startswith("2020-"):
            raise ValueError("STOP: нарушен календарь пакета R68")
        _insert(plans, (model, signal), (execution, integer(r, "lines", 0)), "r68_batches")

    orders = []
    for r in rows:
        signal, execution = day(r["signal"]), day(r["execution"])
        batch, issue = (_model(r["model"]), signal), integer(r, "issue", 1)
        if batch not in plans or plans[batch][0] != execution or (batch, issue) in seen:
            raise ValueError(f"STOP: заявка R68 без единственного пакета {batch}/{issue}")
        seen.add((batch, issue))
        size[batch] += 1
        held, sent, filled = (integer(r, field) for field in ("held", "sent", "filled"))
        limit, close = (Fraction(integer(r, f, 1), 100) for f in ("limit_cents", "close_cents"))
        if r["required_exit"] not in ("True", "False"):
            raise ValueError("STOP: неверный признак обязательного выхода R68")
        required = r["required_exit"] == "True"
        mismatch = (held < 0 or held + min(sent, filled, 0) < 0 or (required and (sent >= 0 or sent != -held))
                    or (filled != 0 and (filled != sent or within(sent, limit, close) is not True)))
        status = "UNKNOWN" if mismatch else "FILLED" if filled else "UNFILLED"
        orders.append(Order(
            "R68", 2020, batch[0], signal, execution, issue, sent, limit, required,
            filled, close, status, "FILL_OR_QUANTITY_CONFLICT" if mismatch else "OK",
        ))
    if any(size[key] != lines for key, (_, lines) in plans.items()):
        raise ValueError("STOP: число подач не совпадает с пакетом R68")
    return orders


def _calendar(daily, signals):
    books = defaultdict(dict)
    for r in daily:
        book, dt = _book(r), day(r["date"])
        _insert(books[book], dt, integer(r, "position_count", 0), "r70_daily")
    next_by_book = {}
    for book, dates in books.items():
        ordered = sorted(dates)
        next_by_book[book] = dict(zip(ordered, (*ordered[1:], None), strict=True))
    markers = {}
    for r in signals:
        book, signal = _book(r), day(r["signal"])
        execution = next_by_book.get(book, {}).get(signal)
        if execution and not execution.startswith(f"{book[0]}-"):
            raise ValueError("STOP: следующая сессия находится вне книги R70")
        _insert(markers, (*book, signal), execution, "r70_signals")
    return markers


def _r70(daily, signals, rows, fills):
    calendar = _calendar(daily, signals)
    orders, order_counts, addressed = [], Counter(), set()
    for r in rows:
        book, signal = _book(r), day(r["date"])
        ordinal, issue = integer(r, "ordinal", 0), integer(r, "issue", 1)
        address = (*book, signal, ordinal)
        if address in addressed:
            raise ValueError(f"STOP: повтор адреса подачи R70 {address}")
        addressed.add(address)
        execution = calendar.get((*book, signal))
        key = (*book, execution, issue)
        sent, limit = integer(r, "field_2"), price(r, "field_3")
        orders.append((book, signal, execution, issue, sent, limit, ordinal))
        if execution is not None:
            order_counts[key] += 1

    observations, fill_addresses = defaultdict(list), set()
    for r in fills:
        book, execution = _book(r), day(r["date"])
        issue, ordinal = integer(r, "issue", 1), integer(r, "ordinal", 0)
        address = (*book, execution, ordinal)
        if address in fill_addresses:
            raise ValueError(f"STOP: повтор адреса исполнения R70 {address}")
        fill_addresses.add(address)
        key = (*book, execution, issue)
        observations[key].append((ordinal, integer(r, "field_3"), price(r, "field_4", blank=True)))

    result, matched = [], set()
    for book, signal, execution, issue, sent, limit, ordinal in orders:
        key = (*book, execution, issue)
        found = observations.get(key, [])
        status, linkage = "UNKNOWN", "OK"
        filled = close = fill_id = None
        if execution is None:
            linkage = "CALENDAR_UNKNOWN"
        elif order_counts[key] != 1 or len(found) > 1:
            linkage = "AMBIGUOUS_EXECUTION_KEY"
        elif not found:
            status = "NO_FILL_ROW"
        else:
            candidate, change, actual = found[0]
            if change != sent:
                linkage = "FILL_QUANTITY_OR_SIDE_CONFLICT"
            elif actual is None:
                filled, fill_id, linkage = change, candidate, "FILL_PRICE_UNKNOWN"
            elif within(sent, limit, actual) is not True:
                linkage = "FILL_LIMIT_CONFLICT"
            else:
                filled, close, fill_id, status = change, actual, candidate, "FILLED"
                matched.add(key)
        result.append(Order(
            "R70", *book, signal, execution, issue, sent, limit, None,
            filled, close, status, linkage, ordinal, fill_id,
        ))
    unused = sum(len(rows) for key, rows in observations.items() if key not in matched)
    return result, unused


def load(folder, scope):
    rows = {name: list(_read(folder, name)) for name in HEADERS}
    for name in HEADERS.keys() & scope["tables"].keys():
        if len(rows[name]) != scope["tables"][name]:
            raise ValueError(f"STOP: расходится численность {name}")
    if len(rows["session"]) != scope["unique_lookup_keys"]:
        raise ValueError("STOP: расходится численность session")
    session = {}
    for raw in rows["session"]:
        key = integer(raw, "issue", 1), day(raw["date"])
        if integer(raw, "paths", 0) not in (0, 1, 2):
            raise ValueError(f"STOP: неверное число путей в session {key}")
        _insert(session, key, raw, "session")
    support = {}
    for raw in rows["signal_support"]:
        version = raw["version"]
        if version not in ("R68", "R70"):
            raise ValueError("STOP: неверная версия сигнальной опоры")
        key = (version, *_book(raw), day(raw["signal"]), integer(raw, "issue", 1))
        _insert(support, key, raw, "signal_support")
    r68 = _r68(rows["r68_batches"], rows["r68_orders"])
    r70, unused = _r70(rows["r70_daily"], rows["r70_signals"], rows["r70_orders"], rows["r70_fills"])
    return [*r68, *r70], session, support, unused
