"""Точные пороги NAV по фиксированным позициям одной книги"""

from dataclasses import dataclass
from fractions import Fraction

from .sources import FIRST, LAST, document, exact, require, verify


@dataclass(frozen=True)
class Bounds:
    equity: Fraction
    total_nav: Fraction
    single_nav: Fraction
    tightest: tuple[str, ...]

    @property
    def minimum_nav(self):
        return max(self.total_nav, self.single_nav)


def required_nav(positions, prices, *, key=()):
    """Получить включительные пороги для долей 80% и 10%"""
    values = {}
    seen = set()
    for sid, held in positions:
        issue = *key, sid
        require(type(sid) is str and sid and sid == sid.strip() and sid not in seen,
                issue, "неверный или повторный выпуск")
        seen.add(sid)
        quantity = exact(held, issue, "количество")
        require(quantity.denominator == 1 and quantity >= 0, issue, "остаток должен быть целым неотрицательным")
        if quantity == 0:
            continue
        price = exact(prices.get(sid), issue, "цена удерживаемого выпуска")
        require(price > 0, issue, "нет положительной цены удерживаемого выпуска", "UNKNOWN")
        values[sid] = quantity * price
    equity = sum(values.values(), Fraction())
    largest = max(values.values(), default=Fraction())
    tightest = tuple(sorted(sid for sid, value in values.items() if value == largest))
    return Bounds(equity, equity * Fraction(5, 4), largest * 10, tightest)


def day_prices(date, source_day, prices_day, pin):
    """Проверить два документа одной текущей даты и вернуть только ее цены"""
    key = date,
    require(pin["date"] == date and FIRST <= date <= LAST and pin["signal"] == "2020-01-31"
            and pin["authorization"] == "NOT_GRANTED"
            and pin["role"] == ("OPENING_ONLY" if date == FIRST else "FIXED_HOLDINGS"),
            key, "опись другой даты или режима")
    verify(source_day, pin["source_sha256"], key, "документа событий")
    verify(prices_day, pin["prices_sha256"], key, "документа цен")
    source = document(source_day, key, "событий дня")
    prices = document(prices_day, key, "цен дня")
    for item, name in ((source, "events"), (prices, "marks")):
        require(item.keys() == {"signal", "date", name} and (item["signal"], item["date"]) == (pin["signal"], date),
                key, "документ другой даты или сигнала")
    require(type(source["events"]) is list and len(source["events"]) == int(pin["source_records"]),
            key, "неполный документ событий", "UNKNOWN")
    marks = prices["marks"]
    require(type(marks) is dict and len(marks) == int(pin["prices"]) == 22,
            key, "неполный документ цен", "UNKNOWN")
    return marks
