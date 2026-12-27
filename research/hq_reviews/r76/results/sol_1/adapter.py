"""Оборот и концентрация по опубликованным дневным суммам одной книги"""

from fractions import Fraction
from itertools import groupby
from typing import NamedTuple, cast


START_MICRO = 100_000_000_000
FIELDS = ("nav_micro", "equity_micro", "largest_micro", "buy_micro", "sell_micro")

# Каждая строка задает сигнал и закрытия его окна по описи R71
WINDOWS = (
    ("2019-12-31",
     "2020-01-02 2020-01-03 2020-01-06 2020-01-07 2020-01-08 2020-01-09 2020-01-10 "
     "2020-01-13 2020-01-14 2020-01-15 2020-01-16 2020-01-17 2020-01-21 2020-01-22 "
     "2020-01-23 2020-01-24 2020-01-27 2020-01-28 2020-01-29 2020-01-30 2020-01-31"),
    ("2020-01-31",
     "2020-02-03 2020-02-04 2020-02-05 2020-02-06 2020-02-07 2020-02-10 2020-02-11 "
     "2020-02-12 2020-02-13 2020-02-14 2020-02-18 2020-02-19 2020-02-20 2020-02-21 "
     "2020-02-24 2020-02-25 2020-02-26 2020-02-27 2020-02-28"),
    ("2020-02-28",
     "2020-03-02 2020-03-03 2020-03-04 2020-03-05 2020-03-06 2020-03-09 2020-03-10 "
     "2020-03-11 2020-03-12 2020-03-13 2020-03-16 2020-03-17 2020-03-18 2020-03-19 "
     "2020-03-20 2020-03-23 2020-03-24 2020-03-25 2020-03-26 2020-03-27 2020-03-30 "
     "2020-03-31"),
    ("2020-03-31",
     "2020-04-01 2020-04-02 2020-04-03 2020-04-06 2020-04-07 2020-04-08 2020-04-09 "
     "2020-04-13 2020-04-14 2020-04-15 2020-04-16 2020-04-17 2020-04-20 2020-04-21 "
     "2020-04-22 2020-04-23 2020-04-24 2020-04-27 2020-04-28 2020-04-29 2020-04-30"),
    ("2020-04-30",
     "2020-05-01 2020-05-04 2020-05-05 2020-05-06 2020-05-07 2020-05-08 2020-05-11 "
     "2020-05-12 2020-05-13 2020-05-14 2020-05-15 2020-05-18 2020-05-19 2020-05-20 "
     "2020-05-21 2020-05-22 2020-05-26 2020-05-27 2020-05-28 2020-05-29"),
    ("2020-05-29",
     "2020-06-01 2020-06-02 2020-06-03 2020-06-04 2020-06-05 2020-06-08 2020-06-09 "
     "2020-06-10 2020-06-11 2020-06-12 2020-06-15 2020-06-16 2020-06-17 2020-06-18 "
     "2020-06-19 2020-06-22 2020-06-23 2020-06-24 2020-06-25 2020-06-26 2020-06-29 "
     "2020-06-30"),
    ("2020-06-30",
     "2020-07-01 2020-07-02 2020-07-06 2020-07-07 2020-07-08 2020-07-09 2020-07-10 "
     "2020-07-13 2020-07-14 2020-07-15 2020-07-16 2020-07-17 2020-07-20 2020-07-21 "
     "2020-07-22 2020-07-23 2020-07-24 2020-07-27 2020-07-28 2020-07-29 2020-07-30 "
     "2020-07-31"),
    ("2020-07-31",
     "2020-08-03 2020-08-04 2020-08-05 2020-08-06 2020-08-07 2020-08-10 2020-08-11 "
     "2020-08-12 2020-08-13 2020-08-14 2020-08-17 2020-08-18 2020-08-19 2020-08-20 "
     "2020-08-21 2020-08-24 2020-08-25 2020-08-26 2020-08-27 2020-08-28 2020-08-31"),
    ("2020-08-31",
     "2020-09-01 2020-09-02 2020-09-03 2020-09-04 2020-09-08 2020-09-09 2020-09-10 "
     "2020-09-11 2020-09-14 2020-09-15 2020-09-16 2020-09-17 2020-09-18 2020-09-21 "
     "2020-09-22 2020-09-23 2020-09-24 2020-09-25 2020-09-28 2020-09-29 2020-09-30"),
    ("2020-09-30",
     "2020-10-01 2020-10-02 2020-10-05 2020-10-06 2020-10-07 2020-10-08 2020-10-09 "
     "2020-10-12 2020-10-13 2020-10-14 2020-10-15 2020-10-16 2020-10-19 2020-10-20 "
     "2020-10-21 2020-10-22 2020-10-23 2020-10-26 2020-10-27 2020-10-28 2020-10-29 "
     "2020-10-30"),
    ("2020-10-30",
     "2020-11-02 2020-11-03 2020-11-04 2020-11-05 2020-11-06 2020-11-09 2020-11-10 "
     "2020-11-11 2020-11-12 2020-11-13 2020-11-16 2020-11-17 2020-11-18 2020-11-19 "
     "2020-11-20 2020-11-23 2020-11-24 2020-11-25 2020-11-27 2020-11-30"),
    ("2020-11-30",
     "2020-12-01 2020-12-02 2020-12-03 2020-12-04 2020-12-07 2020-12-08 2020-12-09 "
     "2020-12-10 2020-12-11 2020-12-14 2020-12-15 2020-12-16 2020-12-17 2020-12-18 "
     "2020-12-21 2020-12-22 2020-12-23 2020-12-24 2020-12-28 2020-12-29 2020-12-30"),
)
CALENDAR = tuple((signal, day) for signal, days in WINDOWS for day in days.split())
DATES = tuple(day for _, day in CALENDAR)
DATE_SET = frozenset(DATES)
FIRSTS = tuple((signal, days.split()[0]) for signal, days in WINDOWS)
EXECUTION_DATES = frozenset(day for _, day in FIRSTS)


class Close(NamedTuple):
    nav: int
    equity: int
    largest: int
    buy: int
    sell: int


class InputIssue(ValueError):
    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status


def read_closes(rows: object) -> dict[str, Close]:
    if rows is None:
        raise InputIssue("UNKNOWN", f"Нет закрытий, начиная с {DATES[0]}")
    if not isinstance(rows, list) or len(rows) > len(DATES):
        raise InputIssue("STOP", "Список закрытий выходит за рамки календаря")
    points, omissions = {}, {}
    previous = ""
    for row in rows:
        if not isinstance(row, dict):
            raise InputIssue("STOP", "Ожидается строка закрытия")
        day = row.get("date")
        if day is not None:
            if not isinstance(day, str) or day not in DATE_SET:
                raise InputIssue("STOP", f"Закрытие вне календаря {day}")
            if day <= previous:
                raise InputIssue("STOP", f"Повтор или перестановка даты {day}")
            previous = day

        values = tuple(row.get(field) for field in FIELDS)
        label = day if day is not None else "строка без даты"
        for field, value in zip(FIELDS, values, strict=True):
            if value is not None and (type(value) is not int or value < 0 or (field == "nav_micro" and value == 0)):
                raise InputIssue("STOP", f"Неверное значение {field}, {label}")
        nav, equity, largest, buy, sell = values
        if ((equity is not None and nav is not None and equity > nav)
                or (largest is not None and nav is not None and largest > nav)
                or (largest is not None and equity is not None and (largest > equity or (equity > 0 and largest == 0)))):
            raise InputIssue("STOP", f"Акции и крупнейшая позиция расходятся с NAV, {label}")
        if day is not None and day not in EXECUTION_DATES and (buy or sell):
            raise InputIssue("STOP", f"Исполнение вне первой сессии сигнального окна {day}")
        if day is not None:
            field = next((name for name, value in zip(FIELDS, values, strict=True) if value is None), None)
            if field is None:
                points[day] = Close(*cast(tuple[int, int, int, int, int], values))
            else:
                omissions[day] = field

    for day in DATES:
        if day not in points:
            if day in omissions:
                raise InputIssue("UNKNOWN", f"Неизвестно {omissions[day]} на закрытии {day}")
            raise InputIssue("UNKNOWN", f"Пропущено закрытие {day}")
    return points


def flags(close: Close) -> tuple[bool, bool]:
    return 5 * close.equity > 4 * close.nav, 10 * close.largest > close.nav


def counts(observations: list[tuple[bool, bool]]) -> dict[str, int]:
    equity = [stock for stock, _ in observations]
    issue = [largest for _, largest in observations]
    joint = [stock and largest for stock, largest in observations]
    either = [stock or largest for stock, largest in observations]
    measures = {"equity": equity, "issue": issue, "joint": joint, "any": either}
    result = {}
    for name, mask in measures.items():
        result[f"{name}_days"] = sum(mask)
        result[f"longest_{name}"] = max((sum(series) for active, series in groupby(mask) if active), default=0)
    return result


def summarize(points: dict[str, Close]) -> dict:
    initial = Close(START_MICRO, 0, 0, 0, 0)
    start_date = FIRSTS[0][0]
    by_signal, signal_flags = [], []
    buy = sell = net_abs = replacement = 0
    signal_gross_bp = Fraction(0)
    for signal, execution_day in FIRSTS:
        before = initial if signal == start_date else points[signal]
        executed = points[execution_day]
        gross = executed.buy + executed.sell
        imbalance = abs(executed.buy - executed.sell)
        paired = 2 * min(executed.buy, executed.sell)
        relative = Fraction(10_000 * gross, before.nav)
        buy += executed.buy
        sell += executed.sell
        net_abs += imbalance
        replacement += paired
        signal_gross_bp += relative
        signal_flags.append(flags(before))
        by_signal.append(dict(signal=signal, first_session=execution_day, nav_before_micro=before.nav,
                              buy_micro=executed.buy, sell_micro=executed.sell, gross_micro=gross,
                              net_abs_micro=imbalance, replacement_micro=paired, gross_bp=str(relative)))

    mean_equity_bp = sum(Fraction(10_000 * p.equity, p.nav) for p in points.values()) / len(DATES)
    gross = buy + sell
    return dict(status="OK", buy_micro=buy, sell_micro=sell, gross_micro=gross,
                gross_bp=str(Fraction(10_000 * gross, START_MICRO)),
                half_gross_bp=str(Fraction(5_000 * gross, START_MICRO)),
                signal_gross_bp=str(signal_gross_bp), net_abs_micro=net_abs, replacement_micro=replacement,
                mean_equity_bp=str(mean_equity_bp), observations=len(DATES),
                signal_closes=dict(observations=len(FIRSTS), **counts(signal_flags)), by_signal=by_signal,
                **counts([flags(points[day]) for day in DATES]))


def process(request: object) -> dict:
    """Вернуть точные сводки при полном ряде из 252 закрытий"""
    try:
        if not isinstance(request, dict) or request.get("op") != "exposure":
            raise InputIssue("STOP", "Ожидается запрос exposure")
        if request.get("model") not in ("H", "B", "M") or request.get("regime") not in ("0", "1", "2"):
            raise InputIssue("STOP", "Неверная книга или режим")
        complete = request.get("complete")
        if complete is None or complete is False:
            raise InputIssue("UNKNOWN", "Полнота годовых закрытий не подтверждена")
        if complete is not True:
            raise InputIssue("STOP", "Полнота должна быть указана логическим флагом")
        return summarize(read_closes(request.get("rows")))
    except InputIssue as error:
        return {"status": error.status, "reason": str(error)}
