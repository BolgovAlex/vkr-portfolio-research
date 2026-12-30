"""Подсчет наблюдавшихся сроков по опубликованным частотам."""

import re


HISTORY = {"p9": 9, "p60": 60}
END_PRICES = ("positive", "quote", "zero", "blank", "absent")
MIN_WAIT = {"price": 1, **HISTORY}


def count_value(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise ValueError(f"Некорректное целое: {value!r}")


def earliest(target, end_price=None):
    if target not in MIN_WAIT:
        raise ValueError(f"Неизвестный target: {target!r}")
    if end_price is not None and end_price not in END_PRICES:
        raise ValueError(f"Неизвестный статус цены: {end_price!r}")
    # Закрытие разорванного месяца служит начальной ценой следующего строгого месяца
    extra = target in HISTORY and end_price is not None and end_price != "positive"
    return MIN_WAIT[target] + extra


def delay(rows):
    """Частоты YES, NO, CENSORED и сумма месяцев для YES."""
    key = None
    yes = no = censored = observed_sum = 0
    for row in rows:
        try:
            target, horizon = row["target"], count_value(row["horizon"])
            first, count = row["first"], count_value(row["n"])
        except KeyError as exc:
            raise ValueError(f"Отсутствует поле частоты: {exc}") from exc
        threshold = earliest(target, row.get("end_price"))
        if horizon == 0:
            raise ValueError("Горизонт должен быть положительным")
        group = row.get("years"), row.get("population"), target, horizon
        if key is not None and key != group:
            raise ValueError("Смешаны разные выборки, цели или горизонты")
        key = group
        if first == "CENSORED":
            censored += count
        elif first == "NO":
            no += count
        else:
            month = count_value(first)
            if not threshold <= month <= horizon:
                raise ValueError(f"Невозможный месяц допуска: {month}, минимум {threshold}, горизонт {horizon}")
            yes += count
            observed_sum += month * count
    return dict(yes=yes, no=no, censored=censored, observed_sum=observed_sum)


def month_index(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", value) is None:
        raise ValueError(f"Некорректный месяц: {value!r}")
    year, month = map(int, value.split("-"))
    return 12 * year + month - 1


def shift_month(value, delta):
    year, month = divmod(month_index(value) + delta, 12)
    return f"{year:04d}-{month + 1:02d}"


def observed_months(origin, last_close):
    return max(0, month_index(last_close) - month_index(origin))
