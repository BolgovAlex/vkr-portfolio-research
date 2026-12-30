"""Срез p9 на сигнале и границы среднего преимущества, без чтения файлов"""

from fractions import Fraction


def index(month):
    if (not isinstance(month, str) or len(month) != 7 or month[4] != "-"
            or not month.isascii() or not (month[:4] + month[5:]).isdecimal()):
        raise ValueError("Ожидается YYYY-MM")
    year, m = int(month[:4]), int(month[5:])
    if not 1972 <= year <= 2021 or not 1 <= m <= 12:
        raise ValueError("Месяц вне календаря R119")
    return (year - 1972)*12 + m - 1


def count(row, key):
    if not isinstance(row, dict) or key not in row:
        raise ValueError(f"Нет поля {key}")
    value = row[key]
    if value in ("UNKNOWN", ""):
        return None
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError(f"Недопустимая численность {key}")


def window(rows, month):
    """Проверка календарных ключей всего входа, чтение итогов только для [t-61, t-2]"""
    t = index(month)
    if not isinstance(rows, (tuple, list)):
        raise ValueError("Ожидается последовательность строк months")
    previous = None
    usable = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Ожидается словарь месяца")
        s = index(row.get("month"))
        if previous is not None and s != previous + 1:
            raise ValueError("Повтор, перестановка или пропуск месяца")
        previous = s
        if t-61 <= s <= t-2:
            usable.append(row)
    if t < 70 or len(usable) < 60:
        return None

    # Знаменатель не зависит от того, удалось ли определить исход
    sizes = [count(row, "p9") for row in usable]
    total = strict = quoted = 0
    for row, size in zip(usable, sizes):
        p = count(row, "strict9")
        q = count(row, "quoted9")
        if size is None or p is None or q is None:
            return None
        if not p <= q <= size:
            raise ValueError("Нарушена вложенность strict9, quoted9, p9")
        total += size
        strict += p
        quoted += q
    return dict(total=total, missing_p=total-strict, missing_q=total-quoted)


def threshold(total, missing):
    """Модуль среднего по известной части должен строго превзойти эту границу"""
    if (type(total) is not int or type(missing) is not int
            or not 0 <= missing <= total):
        raise ValueError("Неверное число неизвестных или общее число пар")
    known = total - missing
    return Fraction(missing, known) if known else None


def interval(total, missing, known_mean):
    """Точный интервал среднего для вкладов из [-1, 1] с известным средним"""
    threshold(total, missing)
    if total == 0:
        return None
    if missing == total:
        return (Fraction(-1), Fraction(1))
    if known_mean is None:
        return None
    if type(known_mean) not in (int, Fraction) or not -1 <= known_mean <= 1:
        raise ValueError("Нужно точное среднее из [-1, 1]")
    observed = (total-missing)*known_mean
    return Fraction(observed-missing, total), Fraction(observed+missing, total)
