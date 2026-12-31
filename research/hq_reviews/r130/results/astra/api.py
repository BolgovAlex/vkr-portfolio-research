"""Входы B на календарном окне, без отбора по составу будущих дат"""

from fractions import Fraction
from math import isfinite

from r130 import feed


MIN_ROWS = 60
MIN_MONTHS = 36


def screen(rows, source):
    """Фиксируем состав до проверки ответов, считаем причины в порядке ключ, поля"""
    if not isinstance(rows, dict):
        raise ValueError(f"{source} - требуется словарь по меткам")
    keep = []
    no_key = 0
    for name, row in rows.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(row, dict):
            raise ValueError(f"{source} - метка или строка")
        try:
            permno, cusip, values = row["permno"], row["cusip"], row[source]
            # Проверка структуры отделена от последовательного подсчета потерь
            a, vol, b, c = (values[k] for k in feed.BFIELDS)
        except (KeyError, TypeError) as err:
            raise ValueError(f"{source} - нет ключа или поля B") from err
        if permno is None and cusip is None:
            no_key += 1
            continue
        if ((permno is not None and (not isinstance(permno, str) or not permno.strip()))
                or (cusip is not None and (not isinstance(cusip, str) or not cusip.strip()))):
            raise ValueError(f"{source} - некорректный кандидат ключа")
        # Числа не округляются, здесь проверяются только конечность и строгий знак
        if (all(type(v) in (float, int) and isfinite(v) for v in (a, vol, b, c))
                and Fraction(str(vol)) > 0):
            keep.append(name)
    return tuple(keep), no_key, len(rows) - no_key - len(keep)


def calendar(signal, history):
    if not isinstance(signal, dict) or not isinstance(signal.get("members"), dict):
        raise ValueError("Нет текущего состава")
    day = signal.get("day")
    if not isinstance(day, str):
        raise ValueError("Нет даты сигнала")
    ends = feed.dates_for(day)
    if not isinstance(history, (tuple, list)) or len(history) != len(ends):
        raise ValueError(f"{day} - требуется ровно 60 календарных пар")
    start = feed.MONTHS[feed.MONTHS.index(ends[0]) - 1]
    for pair, end in zip(history, ends, strict=True):
        if (not isinstance(pair, dict) or pair.get("start") != start or pair.get("day") != end
                or end >= day or not isinstance(pair.get("rows"), dict)):
            raise ValueError(f"{day} - нарушена пара {start} - {end}")
        start = end


def observed(pair, keys, sample):
    """Для ANY запрашивается только маска. Ноль известен в числовых ветвях"""
    n = 0
    for key in keys:
        try:
            flag = feed.usable(pair, pair["rows"][key], sample)
        except KeyError as err:
            raise ValueError(f"{pair['day']} - отсутствует поле для {sample}") from err
        if type(flag) is not bool:
            raise ValueError(f"{pair['day']} - неверная маска {sample}")
        n += flag
    return n


def result(current, counts):
    good = sum(n >= MIN_ROWS for n in counts)
    return dict(counts=counts, good=good, ready=good >= MIN_MONTHS, current=tuple(sorted(current)))


def support(signal, history, sample) -> dict:
    """Один сигнал. Сохранить позиции пустых месяцев и их нулевые счетчики"""
    if sample not in feed.SAMPLES:
        raise ValueError("Ожидается BASE, EARLY или ANY")
    calendar(signal, history)
    current, _, _ = screen(signal["members"], "values")
    counts = tuple(observed(pair, screen(pair["rows"], "features")[0], sample)
                   for pair in history)
    return result(current, counts)
