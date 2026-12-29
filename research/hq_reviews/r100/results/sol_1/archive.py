"""Чтение двух таблиц роли и сверка зависимых полей R100"""

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


REVISION = "93a6f6c1580c28f9d4975d51d68599bed40b473f"
SHARED = Path("research/hq_reviews/r100/shared")
YEARS = (2019, 2020, 2021)
MODELS = ("H", "B", "M")
BOOK_KEYS = tuple((year, model) for year in YEARS for model in MODELS)
MONTHS = tuple(range(1, 13))
DISCOUNTS = (0, 10, 50, 100, 500)
FEES = (0, 3, 5, 10, 25, 50)
START_MICRO = 100_000_000_000
BP_SCALE = 10_000


def number(value):
    return Fraction(value) if value != "" else None


def require(condition, label):
    if not condition:
        raise ValueError(label)


def canonical_date(value):
    require(date.fromisoformat(value).isoformat() == value, f"Неверная дата {value}")
    return value


def insert_unique(target, key, value, label):
    require(key not in target, f"Дубликат {label} {key}")
    target[key] = value


@dataclass(frozen=True, slots=True)
class Batch:
    year: int
    model: str
    month: int
    execution: str
    gross: Fraction | None
    proxy: Fraction | None
    strict_status: str
    recorded: int
    missing: int

    @classmethod
    def from_row(cls, row):
        batch = cls(
            int(row["year"]), row["model"], int(row["month"]), canonical_date(row["execution"]),
            number(row["gross_micro"]), number(row["proxy_micro"]), row["strict_status"],
            int(row["recorded"]), int(row["missing"]),
        )
        key = (batch.year, batch.model, batch.month)
        when = date.fromisoformat(batch.execution)
        require((when.year, when.month) == (batch.year, batch.month), f"Месяц партии {key}")
        require(batch.recorded >= 0 and batch.missing >= 0, f"Покрытие партии {key}")
        require(batch.gross is None or batch.gross >= 0, f"Номинал партии {key}")
        require(batch.proxy is None or batch.proxy > 0, f"База партии {key}")
        fee, after = number(row["fees_micro"]), number(row["nav_after_micro"])
        if batch.month == 1:
            require(batch.strict_status == "OK", f"Допуск первой базы {key}")
            require(batch.proxy is None or batch.proxy == START_MICRO, f"Первая база {key}")
        else:
            require(batch.strict_status == "UNKNOWN", f"Статус приближения {key}")
            if None not in (batch.proxy, fee, after):
                require(batch.proxy == after + fee, f"Сверка приближенной базы {key}")
        return batch


@dataclass(frozen=True, slots=True)
class Terminal:
    year: int
    model: str
    date: str
    b: int
    f: int
    nav: Fraction | None
    stocks: Fraction | None
    rights: Fraction | None
    gross: Fraction | None
    fee: Fraction | None
    value: Fraction | None

    @classmethod
    def from_row(cls, row):
        result = cls(
            int(row["year"]), row["model"], canonical_date(row["date"]), int(row["b"]), int(row["f"]),
            number(row["nav_micro"]), number(row["stocks_micro"]), number(row["rights_micro"]),
            number(row["gross_micro"]), number(row["fee_micro"]), number(row["value_micro"]),
        )
        key = (result.year, result.model, result.b, result.f)
        require(result.date == f"{result.year}-12-31", f"Последнее закрытие {key}")
        require(result.nav is None or result.nav > 0, f"Знаменатель выхода {key}")
        require(result.stocks is None or result.stocks >= 0, f"Акции на выходе {key}")
        require(result.gross is None or result.gross >= 0, f"Номинал выхода {key}")
        components = [number(row["cash_micro"]), number(row["sales_micro"]), result.rights, result.stocks]
        if result.nav is not None and None not in components:
            require(sum(components) == result.nav, f"Итоговая отметка {key}")
        if None not in (result.gross, result.stocks):
            require(result.gross == result.stocks * Fraction(BP_SCALE-result.b, BP_SCALE),
                    f"Зависимость номинала от скидки {key}")
        if None not in (result.gross, result.fee):
            require(result.fee == result.gross * Fraction(result.f, BP_SCALE), f"Комиссия выхода {key}")
        net = number(row["net_micro"])
        if None not in (net, result.gross, result.fee):
            require(net == result.gross - result.fee, f"Чистый номинал {key}")
        if None not in (result.value, result.nav, result.stocks, net):
            require(result.value == result.nav - result.stocks + net, f"Оценка после выхода {key}")
        return result


def read_archive(repo):
    paths = {name: repo / SHARED / f"{name}.csv" for name in ("turnover", "end")}
    data = {}
    for name, path in paths.items():
        with path.open(encoding="utf-8", newline="") as stream:
            data[name] = list(csv.DictReader(stream))
    hashes = {path.name: sha256(path.read_bytes()).hexdigest() for path in paths.values()}

    months = {}
    for row in data["turnover"]:
        batch = Batch.from_row(row)
        insert_unique(months, (batch.year, batch.model, batch.month), batch, "turnover")
    expected = {(*key, month) for key in BOOK_KEYS for month in MONTHS}
    require(set(months) == expected, "Состав месячных партий")

    terminal = {}
    invariants = defaultdict(set)
    fee_groups = defaultdict(set)
    for row in data["end"]:
        entry = Terminal.from_row(row)
        key = (entry.year, entry.model)
        insert_unique(terminal, (*key, entry.b, entry.f), entry, "end")
        for field in ("nav", "stocks", "rights"):
            value = getattr(entry, field)
            if value is not None:
                invariants[(*key, field)].add(value)
        if entry.gross is not None:
            fee_groups[(*key, entry.b)].add(entry.gross)

    require(set(terminal) == {(*key, b, f) for key in BOOK_KEYS for b in DISCOUNTS for f in FEES},
            "Состав строк конца года")
    require(all(len(values) == 1 for values in invariants.values()), "Отметка меняется по вариантам выхода")
    require(all(len(values) == 1 for values in fee_groups.values()), "Номинал продажи зависит от комиссии")
    books = {key: tuple(months[(*key, month)] for month in MONTHS) for key in BOOK_KEYS}
    return books, terminal, hashes
