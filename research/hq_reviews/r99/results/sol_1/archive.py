"""Чтение разрешенной проекции R99"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from pathlib import Path


REVISION = "92cff144d859dc3259d86781be9c00801bf24332"
SHARED = Path("research/hq_reviews/r99/shared")
YEARS = (2019, 2020, 2021)
MODELS = ("H", "B", "M")
MONTHS = tuple(range(1, 13))
SOURCES = ("frontier", "orders", "packets", "points", "years")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def optional_int(value):
    return int(value) if value != "" else None


def day(value):
    require(date.fromisoformat(value).isoformat() == value, f"Неверная дата {value}")
    return value


def index(records, key, label):
    result = {}
    for record in records:
        identifier = key(record)
        require(identifier not in result, f"Дубликат {label} {identifier}")
        result[identifier] = record
    return result


def book_key(row):
    return int(row["year"]), row["model"]


def packet_key(row):
    return (*book_key(row), int(row["month"]))


@dataclass(frozen=True, slots=True)
class Order:
    signal: str
    execution: str
    security_id: str
    submitted: int
    limit_cents: int | None
    qty: int | None
    price_cents: int | None
    status: str

    @classmethod
    def from_row(cls, row):
        order = cls(
            day(row["signal"]), day(row["execution"]), row["security_id"],
            int(row["submitted"]), optional_int(row["limit_cents"]), optional_int(row["filled"]),
            optional_int(row["price_cents"]), row["status"],
        )
        require(order.submitted and order.security_id, f"Нет подачи {row}")
        require(order.limit_cents is None or order.limit_cents > 0, f"Лимит {row}")
        if order.status == "RECORDED":
            require(
                order.qty is None or (order.qty * order.submitted > 0
                                      and abs(order.qty) <= abs(order.submitted)),
                f"Знак или количество исполнения {row}",
            )
            require(order.price_cents is None or order.price_cents > 0, f"База исполнения {row}")
        else:
            require(
                order.status == "UNKNOWN" and order.qty is None and order.price_cents is None,
                f"Неизвестное исполнение {row}",
            )
        return order


@dataclass(frozen=True, slots=True)
class Packet:
    month: int
    signal: str
    execution: str
    end: str
    cash: int | None
    reserve: int | None
    prior_status: str
    sale_status: str
    first_zero: str | None
    orders: tuple[Order, ...]

    @classmethod
    def from_row(cls, row, orders):
        packet = cls(
            int(row["month"]), day(row["signal"]), day(row["execution"]), day(row["end"]),
            optional_int(row["cash_micro"]), optional_int(row["reserve_micro"]), row["prior_status"],
            row["sale_status"], day(row["first_zero"]) if row["first_zero"] else None,
            tuple(sorted(orders, key=lambda order: order.security_id)),
        )
        key = packet_key(row)
        require(
            packet.signal < packet.execution <= packet.end
            and date.fromisoformat(packet.execution).year == key[0]
            and date.fromisoformat(packet.execution).month == key[2],
            f"Календарь {key}",
        )
        index(orders, lambda order: order.security_id, key)
        require(
            all((order.signal, order.execution) == (packet.signal, packet.execution)
                for order in orders), f"Даты заявки {key}",
        )
        require(
            (len(orders), len(packet.recorded)) == (int(row["submitted"]), int(row["recorded"])),
            f"Число заявок и исполнений {key}",
        )
        buys = [order for order in orders if order.submitted > 0]
        if packet.reserve is not None and all(o.limit_cents is not None for o in buys):
            require(
                packet.reserve == sum(o.submitted * o.limit_cents * 10_003 for o in buys),
                f"Резерв покупок {key}",
            )
        if all(o.qty is not None and o.price_cents is not None for o in packet.recorded):
            buy = sum(o.qty * o.price_cents for o in packet.recorded if o.qty > 0)
            sell = sum(-o.qty * o.price_cents for o in packet.recorded if o.qty < 0)
            totals = tuple(optional_int(row[f"{f}_micro"]) for f in ("buy", "sell", "fees"))
            require(
                all(ref is None or value == ref
                    for value, ref in zip((10_000 * buy, 10_000 * sell, 3 * (buy + sell)), totals)),
                f"Номиналы и комиссия {key}",
            )
        require(packet.prior_status in {"PASS", "UNKNOWN", ""}, f"Перенос выручки {key}")
        require(
            packet.sale_status in {"CLEARED", "NO_RECORDED_SALE", "UNKNOWN", ""},
            f"Сведения о продаже {key}",
        )
        if packet.first_zero is not None:
            require(packet.execution <= packet.first_zero <= packet.end, f"Дата погашения {key}")
        return packet

    @property
    def recorded(self):
        return tuple(order for order in self.orders if order.status == "RECORDED")

    def cleared_before(self, signal):
        return self.sale_status == "NO_RECORDED_SALE" or (
            self.sale_status == "CLEARED" and self.first_zero is not None and self.first_zero < signal
        )


@dataclass(frozen=True, slots=True)
class Book:
    year: int
    model: str
    packets: tuple[Packet, ...]


@dataclass(frozen=True, slots=True)
class Interval:
    lo: int
    hi: int
    status: str
    y_min: int | None


def parse_front(rows):
    by_year = defaultdict(list)
    for row in rows:
        year, upper = int(row["year"]), int(row["u"])
        y = optional_int(row["y_min"])
        status = row["status"]
        require(year in YEARS and upper >= 0 and status in {"PASS", "FAIL", "UNKNOWN"},
                f"Строка границы {row}")
        if status == "PASS" and y is None:
            status = "UNKNOWN"
        require(
            (status == "PASS" and 0 <= y <= upper) or (status != "PASS" and y is None),
            f"Координата границы {row}",
        )
        by_year[year].append((upper, Interval(int(row["x_lo"]), int(row["x_hi"]), status, y)))

    require(set(by_year) == set(YEARS), "Годы границы")
    result = {}
    for year, group in by_year.items():
        upper = group[0][0]
        require(all(u == upper for u, _ in group), f"Разные верхние пределы {year}")
        intervals = sorted((interval for _, interval in group), key=lambda interval: interval.lo)
        cursor = 0
        previous_y = None
        for interval in intervals:
            require(interval.lo == cursor and interval.lo <= interval.hi <= upper,
                    f"Разрыв границы {year} {interval}")
            if interval.status == "PASS":
                require(previous_y is None or previous_y > interval.y_min, f"Нарушена граница {year}")
                previous_y = interval.y_min
            elif interval.status == "FAIL":
                require(previous_y is None, f"Область перестала проходить с ростом x в {year}")
            cursor = interval.hi + 1
        require(cursor == upper + 1, f"Правая граница {year}")
        result[year] = (upper, intervals)
    return result


def read_archive(repo):
    paths = {name: repo / SHARED / f"{name}.csv" for name in SOURCES}
    tables = {}
    for name, path in paths.items():
        with path.open(encoding="utf-8", newline="") as stream:
            tables[name] = list(csv.DictReader(stream))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths.values()}

    order_groups = defaultdict(list)
    prices = defaultdict(set)
    for row in tables["orders"]:
        order = Order.from_row(row)
        order_groups[packet_key(row)].append(order)
        if order.status == "RECORDED" and order.price_cents is not None:
            prices[int(row["year"]), order.execution, order.security_id].add(order.price_cents)
    conflicts = defaultdict(list)
    for (year, when, security), values in sorted(prices.items()):
        if len(values) > 1:
            conflicts[year].append(dict(date=when, security_id=security, prices_cents=sorted(values)))

    packets = index(tables["packets"], packet_key, "packets")
    years = index(tables["years"], book_key, "years")
    required_books = {(year, model) for year in YEARS for model in MODELS}
    required_packets = {(*key, month) for key in required_books for month in MONTHS}
    require(set(years) == required_books, "Состав книг")
    require(set(packets) == required_packets and set(order_groups) <= required_packets, "Состав партий")

    books = {}
    for year in YEARS:
        books[year] = []
        for model in MODELS:
            keys = [(year, model, m) for m in MONTHS]
            series = tuple(Packet.from_row(packets[key], order_groups[key]) for key in keys)
            annual = years[year, model]
            require(
                series[0].signal == day(annual["start"]) == f"{year-1}-12-31"
                and series[-1].end == day(annual["end"]) == f"{year}-12-31"
                and all(a.end == b.signal for a, b in zip(series, series[1:])),
                f"Границы книги {year}/{model}",
            )
            require(
                sum(len(p.orders) for p in series) == int(annual["submitted"])
                and sum(len(p.recorded) for p in series) == int(annual["recorded"]),
                f"Число строк книги {year}/{model}",
            )
            books[year].append(Book(year, model, series))
    points = index(tables["points"], lambda row: (int(row["year"]), row["case"]), "points")
    frontiers = parse_front(tables["frontier"])
    recorded = [order for group in books.values() for book in group
                for packet in book.packets for order in packet.recorded]
    if recorded and all(order.qty is not None and order.price_cents is not None for order in recorded):
        upper = max(10_000, max((abs(order.qty) * order.price_cents + 99) // 100 for order in recorded))
        require(all(ceiling == upper for ceiling, _ in frontiers.values()), "Общий верхний предел")
    return books, frontiers, points, dict(conflicts), hashes
