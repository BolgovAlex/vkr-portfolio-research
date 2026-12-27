"""Проверка уже обрезанного причинного среза R71"""

import re
from datetime import date
from fractions import Fraction


FIELDS = ("t", "date", "scale", "signal", "next_close")
FRACTION = re.compile(r"[+-]?[0-9]+(?:/[0-9]+)?")


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.response = {"status": status, "key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def present(row, field, key):
    value = row.get(field)
    require(value not in (None, "", "UNKNOWN"), key, "Нет обязательного значения", "UNKNOWN")
    return value


def iso_day(value, key):
    require(isinstance(value, str), key, "Ожидается дата YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise Refusal("STOP", key, "Ожидается дата YYYY-MM-DD") from error
    require(parsed.isoformat() == value, key, "Ожидается дата YYYY-MM-DD")
    return value


def scale_value(value, key):
    require(isinstance(value, str) and FRACTION.fullmatch(value), key, "Ожидается строка целого или дроби p/q")
    try:
        ratio = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Refusal("STOP", key, "Некорректная дробь") from error
    require(ratio > 0, key, "Коэффициент должен быть положительным")
    return ratio


def process(request):
    """Вернуть последнюю запись подтвержденного префикса"""
    try:
        require(isinstance(request, dict), "request", "Ожидается словарь")
        require(present(request, "op", "op") == "slice", "op", "Ожидается операция slice")
        regime = present(request, "regime", "regime")
        require(type(regime) is int and regime in (0, 1, 2), "regime", "Ожидается целый режим 0, 1 или 2")
        through = iso_day(present(request, "through", "through"), "through")
        timeline = present(request, "timeline", "timeline")
        require(isinstance(timeline, list), "timeline", "Ожидается список")
        require(timeline, "timeline", "Нет начальной оценки", "UNKNOWN")

        previous_date = ""
        previous_signal = 0
        for expected, row in enumerate(timeline):
            key = f"timeline/{expected}"
            require(isinstance(row, dict), key, "Ожидается запись шкалы")
            stamp = iso_day(present(row, "date", f"{key}/date"), f"{key}/date")
            require(stamp <= through, f"{key}/date", "Хвост за границей в запросе")
            require(stamp > previous_date, f"{key}/date", "Даты повторены или идут вне порядка")
            step = present(row, "t", f"{key}/t")
            require(type(step) is int and step == expected, f"{key}/t", "Шаги должны идти подряд от нуля")
            scale = scale_value(present(row, "scale", f"{key}/scale"), f"{key}/scale")
            signal = present(row, "signal", f"{key}/signal")
            next_close = present(row, "next_close", f"{key}/next_close")
            for name, flag in (("signal", signal), ("next_close", next_close)):
                require(type(flag) is int and flag in (0, 1), f"{key}/{name}", "Ожидается целый признак 0 или 1")
            require(next_close == previous_signal, f"{key}/next_close", "Флаг следующего закрытия расходится с предыдущим сигналом")
            if expected == 0:
                require(scale == 1 and signal == 1, key, "Старт должен иметь сигнал и единичную шкалу")
            previous_date, previous_signal = stamp, signal
        require(previous_date == through, "through", "Текущая дата отсутствует в префиксе", "UNKNOWN")
        return {"status": "OK", **{field: row[field] for field in FIELDS}}
    except Refusal as error:
        return error.response
