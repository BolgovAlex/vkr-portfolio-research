"""Точная сверка денежного баланса и условной проекции R90"""

from dataclasses import dataclass
from datetime import date
from fractions import Fraction


KEY = ("year", "period", "signal", "start", "end")
MODELS = ("H", "B", "M")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
COMPONENTS = ("marked_positions_usd", "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd")
DELTA_FIELDS = tuple(f"delta_{name}" for name in COMPONENTS)


class Refusal(Exception):
    def __init__(self, status, key, reason):
        self.status = status
        self.issue = {"key": key, "reason": reason}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def iso(value, key):
    need(isinstance(value, str), key, "Требуется дата ISO")
    try:
        day = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Неверная дата ISO") from error
    need(day.isoformat() == value, key, "Неверная дата ISO")
    return day


def fraction(value, key, *, optional=False, positive=False, nonnegative=False):
    if optional and value == "":
        return None
    need(isinstance(value, str) and bool(value), key, "Отсутствует числовое поле", "UNKNOWN")
    try:
        amount = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Refusal("STOP", key, "Неверная дробь") from error
    need((not positive or amount > 0) and (not nonnegative or amount >= 0),
         key, "Величина вне допустимой области")
    return amount


def natural(value, key):
    need(isinstance(value, str) and value.isascii() and value.isdecimal(), key, "Неверное целое значение")
    return int(value)


@dataclass(frozen=True)
class Balance:
    date: str
    nav: Fraction
    components: tuple[Fraction, Fraction, Fraction, Fraction]
    positions: int

    @classmethod
    def from_row(cls, row):
        label = f"{row['year']}/{row['model']}/{row['date']}"
        iso(row["date"], label)
        nav = fraction(row["nav_usd"], label, positive=True)
        parts = tuple(fraction(row[field], f"{label}/{field}") for field in COMPONENTS)
        need(sum(parts) == nav, label, "Статьи баланса не сходятся с NAV")
        return cls(row["date"], nav, parts, natural(row["position_count"], label))


@dataclass(frozen=True)
class Book:
    nav_start: Fraction
    nav_end: Fraction
    fee: Fraction
    positions: int
    transitions: int

    @property
    def change(self):
        return self.nav_end - self.nav_start

    @property
    def performance(self):
        return Fraction(self.change, self.nav_start)

    @property
    def growth(self):
        return Fraction(self.nav_end, self.nav_start)


@dataclass(frozen=True)
class Holding:
    security: str
    quantities: dict
    per_share_usd: Fraction | None
    status: str
    first_problem: str


def movement(before, after, key):
    need(before.date < after.date, key, "Даты соседних закрытий не возрастают")
    change = after.nav - before.nav
    parts = tuple(right - left for left, right in zip(before.components, after.components, strict=True))
    need(sum(parts) == change, key, "Переход NAV не сходится по статьям")
    money = parts[1:]
    # Взаимная компенсация чистых изменений денежных статей
    offset = min(sum(value for value in money if value > 0), -sum(value for value in money if value < 0))
    return dict(zip(DELTA_FIELDS, parts, strict=True)) | dict(
        delta_money_usd=sum(money), delta_nav_usd=change, money_offset_usd=offset,
    )


def reconcile(book, history, start, end, key):
    """Проверить все соседние закрытия периода, начальное и конечное состояния"""
    need(len(history) == book.transitions + 1 and history[0].date == start and history[-1].date == end,
         key, "Пропуск закрытия или неверная длина периода")
    need(history[0].nav == book.nav_start and history[-1].nav == book.nav_end
         and history[0].positions == book.positions,
         key, "Границы периода расходятся с сохраненным счетом")
    need(all(row.positions == book.positions for row in history[:-1]),
         key, "Число позиций изменилось до выходного пакета")
    daily = [dict(date=right.date, previous_date=left.date, nav_before_usd=left.nav, nav_after_usd=right.nav,
                  **movement(left, right, f"{key}/{right.date}"))
             for left, right in zip(history, history[1:])]
    total = movement(history[0], history[-1], key)
    need(total["delta_nav_usd"] == book.change and all(
        total[field] == sum(row[field] for row in daily)
        for field in (*DELTA_FIELDS, "delta_money_usd", "delta_nav_usd")
    ), key, "Сумма соседних изменений расходится с двумя концами")
    return total, daily


def project(holdings, weights):
    """Линейная проекция. Нулевой коэффициент сокращается до обращения к исходу"""
    known = Fraction(0)
    missing, canceled = [], []
    for row in holdings:
        coefficient = sum(weight * row.quantities[model] for model, weight in weights.items())
        if row.per_share_usd is not None:
            known += coefficient * row.per_share_usd
        elif coefficient:
            missing.append(row.security)
        else:
            canceled.append(row.security)
    return dict(value=None if missing else known, known_part=known, missing=missing, canceled=canceled)


def compare_pair(left_model, right_model, left, right, holdings):
    projection = project(holdings, {left_model: Fraction(1, left.nav_start),
                                    right_model: -Fraction(1, right.nav_start)})
    observed = left.performance - right.performance
    fee = left.fee / left.nav_start - right.fee / right.nav_start
    value = projection["value"]
    return dict(observed_diff=observed, fee_diff=fee, projected_diff=value,
                residual=observed + fee - value if value is not None else None,
                known_projected_diff=projection["known_part"],
                unknown=projection["missing"], canceled=projection["canceled"])
