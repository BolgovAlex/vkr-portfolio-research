"""Чтение и сверка пяти разрешенных таблиц R98"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from cash_math import BP_SCALE, CONTROL_BP, FEE_BP, MAX_BP, coefficient


BASE_SHA = "ee24c14effe6d0ffd8aee71499e158b8cfa88184"
SHARED = Path("research/hq_reviews/r98/shared")
YEARS = (2019, 2020, 2021)
MODELS = ("H", "B", "M")
BOOK_KEYS = tuple((year, model) for year in YEARS for model in MODELS)
MONTHS = tuple(range(1, 13))
SOURCES = ("orders", "packets", "years", "controls", "domain")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def day(value):
    require(date.fromisoformat(value).isoformat() == value, f"Неверная дата {value}")
    return value


def index(records, key, label):
    indexed = {}
    for record in records:
        identifier = key(record)
        require(identifier not in indexed, f"Дубликат в {label}: {identifier}")
        indexed[identifier] = record
    return indexed


@dataclass(frozen=True)
class Order:
    signal: str
    execution: str
    security_id: str
    qty: int
    limit_cents: int
    filled: int | None
    price_cents: int | None

    @classmethod
    def from_row(cls, row):
        order = cls(
            day(row["signal"]), day(row["execution"]), row["security_id"],
            int(row["submitted"]), int(row["limit_cents"]),
            int(row["filled"]) if row["filled"] else None,
            int(row["price_cents"]) if row["price_cents"] else None,
        )
        require(order.qty and order.limit_cents > 0 and order.security_id, f"Подача: {row}")
        if row["status"] == "RECORDED":
            require(
                order.filled and order.filled * order.qty > 0
                and abs(order.filled) <= abs(order.qty)
                and order.price_cents is not None and order.price_cents > 0,
                f"Запись исполнения: {row}",
            )
        else:
            require(
                row["status"] == "UNKNOWN" and order.filled is None
                and order.price_cents is None, f"Неизвестное исполнение: {row}",
            )
        return order

    @property
    def reservation(self):
        return coefficient(self.qty) * self.limit_cents if self.qty > 0 else 0


@dataclass(frozen=True)
class Packet:
    year: int
    model: str
    month: int
    signal: str
    execution: str
    end: str
    cash: int
    day_cash: int
    reserve: int
    prior_status: str
    sale_status: str
    first_zero: str | None
    orders: tuple[Order, ...]

    @classmethod
    def from_row(cls, row, orders):
        packet = cls(
            int(row["year"]), row["model"], int(row["month"]),
            day(row["signal"]), day(row["execution"]), day(row["end"]),
            int(row["cash_micro"]), int(row["day_cash_micro"]), int(row["reserve_micro"]),
            row["prior_status"], row["sale_status"],
            day(row["first_zero"]) if row["first_zero"] else None, tuple(orders),
        )
        label = f"{packet.year}/{packet.model}/{packet.month}"
        index(orders, lambda order: order.security_id, label)
        require(
            packet.signal < packet.execution <= packet.end
            and date.fromisoformat(packet.execution).year == packet.year
            and date.fromisoformat(packet.execution).month == packet.month,
            f"Календарь партии {label}",
        )
        require(
            all((order.signal, order.execution) == (packet.signal, packet.execution)
                for order in orders), f"Даты заявки {label}",
        )
        fills = packet.fills
        require(
            (len(orders), len(fills)) == (int(row["submitted"]), int(row["recorded"])),
            f"Число заявок и исполнений {label}",
        )
        buy_amount = sum(o.filled * o.price_cents for o in fills if o.filled > 0)
        sell_amount = sum(-o.filled * o.price_cents for o in fills if o.filled < 0)
        require(
            (buy_amount * BP_SCALE, sell_amount * BP_SCALE, (buy_amount + sell_amount) * FEE_BP)
            == (int(row["buy_micro"]), int(row["sell_micro"]), int(row["fees_micro"])),
            f"Номиналы и комиссия {label}",
        )
        require(
            sum(order.reservation for order in orders) == packet.reserve,
            f"Резерв покупок {label}",
        )
        require(packet.prior_status in {"PASS", "UNKNOWN"}, f"Учет выручки {label}")
        if packet.sale_status == "CLEARED":
            clear = packet.first_zero is not None and packet.execution <= packet.first_zero <= packet.end
            require(sell_amount > 0 and clear, f"Дата погашения продаж {label}")
        elif packet.sale_status == "NO_RECORDED_SALE":
            require(sell_amount == 0 and packet.first_zero is None, f"Запись продажи {label}")
        else:
            require(packet.sale_status == "UNKNOWN", f"Сведения о продаже {label}")
        return packet

    @property
    def fills(self):
        return tuple(order for order in self.orders if order.filled is not None)

    @property
    def unknown_buys(self):
        return tuple(order for order in self.orders if order.filled is None and order.qty > 0)

    @property
    def omitted_reserve(self):
        return sum(order.reservation for order in self.unknown_buys)

    @property
    def surplus(self):
        return self.cash - self.reserve

    def sale_cleared_before(self, signal):
        return self.sale_status == "NO_RECORDED_SALE" or (
            self.sale_status == "CLEARED" and self.first_zero < signal
        )


@dataclass(frozen=True)
class Control:
    buy: int
    sell: int
    prior: int | None
    slack: int | None
    cash_status: str
    limit_conflicts: int
    limit_status: str

    @classmethod
    def from_row(cls, row):
        control = cls(
            int(row["buy_extra_micro"]), int(row["sell_extra_micro"]),
            int(row["prior_micro"]) if row["prior_micro"] else None,
            int(row["slack_micro"]) if row["slack_micro"] else None,
            row["cash_status"], int(row["limit_conflicts"]), row["limit_status"],
        )
        require(control.buy >= 0 and control.sell >= 0, f"Контроль расходов: {row}")
        require(control.cash_status in {"PASS", "FAIL", "UNKNOWN"}, f"Контроль кассы: {row}")
        require(
            control.limit_conflicts >= 0
            and (control.limit_status == "FAIL" if control.limit_conflicts else
                 control.limit_status in {"PASS", "UNKNOWN"}), f"Контроль цены: {row}",
        )
        return control


@dataclass(frozen=True)
class Domain:
    status: str
    bp: Fraction | None

    @classmethod
    def from_row(cls, row):
        bp = Fraction(row["last_bp"]) if row["last_bp"] else None
        status = row["status"]
        require(
            (status == "BOUND" and bp is not None and 0 <= bp < MAX_BP)
            or (status == "FULL" and bp == MAX_BP)
            or (status in {"EMPTY", "UNKNOWN"} and bp is None),
            f"Общая граница: {row}",
        )
        return cls(status, bp)


@dataclass(frozen=True)
class Book:
    year: int
    model: str
    packets: tuple[Packet, ...]
    controls: dict
    joint: Domain


def book_key(row):
    return int(row["year"]), row["model"]


def packet_key(row):
    return (*book_key(row), int(row["month"]))


def read_archive(repo):
    paths = {name: repo / SHARED / f"{name}.csv" for name in SOURCES}
    tables = {name: rows(path) for name, path in paths.items()}
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths.values()}
    order_groups = defaultdict(list)
    for row in tables["orders"]:
        order_groups[packet_key(row)].append(Order.from_row(row))
    packets = index(tables["packets"], packet_key, "packets")
    controls = index(tables["controls"], lambda row: (*packet_key(row), int(row["bp"])), "controls")
    years = index(tables["years"], book_key, "years")
    domains = index(tables["domain"], book_key, "domain")

    expected = {(*key, month) for key in BOOK_KEYS for month in MONTHS}
    require(set(packets) == expected and set(order_groups) <= expected, "Состав партий")
    require(set(controls) == {(*key, bp) for key in expected for bp in CONTROL_BP}, "Ключи контроля")
    require(set(years) == set(domains) == set(BOOK_KEYS), "Состав книг")

    books = []
    for key in BOOK_KEYS:
        series = tuple(Packet.from_row(packets[(*key, m)], order_groups[(*key, m)]) for m in MONTHS)
        annual = years[key]
        require(
            series[0].signal == day(annual["start"]) == f"{key[0]-1}-12-31"
            and series[-1].end == day(annual["end"]) == f"{key[0]}-12-31"
            and all(a.end == b.signal for a, b in zip(series, series[1:])),
            f"Даты книги {key}",
        )
        require(
            sum(len(p.orders) for p in series) == int(annual["submitted"])
            and sum(len(p.fills) for p in series) == int(annual["recorded"])
            and int(annual["transitions"]) > 0,
            f"Годовые итоги книги {key}",
        )
        checks = {(m, bp): Control.from_row(controls[(*key, m, bp)]) for m in MONTHS for bp in CONTROL_BP}
        books.append(Book(*key, series, checks, Domain.from_row(domains[key])))
    return books, hashes
