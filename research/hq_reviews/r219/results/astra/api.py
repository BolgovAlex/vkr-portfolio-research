"""Первый возврат к уровню входа на месячных закрытиях STRICT"""

from pathlib import Path
import sys

REVIEWS = str(Path(__file__).resolve().parents[3])
if REVIEWS not in sys.path:
    sys.path.insert(0, REVIEWS)
from r219 import feed


def _waits(levels):
    """Месяцы до первого касания или превышения, None при обрыве наблюдения"""
    n = len(levels) - 1
    waits = [None] * n
    pending = []
    for j, current in enumerate(levels):
        while pending and levels[pending[-1]] <= current:
            i = pending.pop()
            waits[i] = j - i
        # Сначала закрываем старые входы, последняя точка не открывает новый
        if j < n:
            pending.append(j)
    return waits


def _horizon(levels, waits, h):
    n = len(waits)
    feed.require(1 <= h <= n, "срок")
    eligible = n + 1 - h
    no_return = end_below = fell_again = 0
    for i in range(eligible):
        returned = waits[i] is not None and waits[i] <= h
        below = levels[i + h] < levels[i]
        no_return += not returned
        end_below += below
        fell_again += returned and below
    feed.require(end_below == no_return + fell_again, "исходы входа")
    unresolved = sum(waits[i] is None for i in range(eligible, n))
    return {
        "eligible": eligible, "no_return": no_return, "end_below": end_below,
        "fell_again": fell_again, "lower": no_return, "upper": no_return + unresolved,
    }


def _sign(x, y):
    return int(x > y) - int(x < y)


def _possible(left, right):
    """Знаки разности счетчиков на всех входах при раздельных продолжениях"""
    low = _sign(left["lower"], right["upper"])
    high = _sign(left["upper"], right["lower"])
    return list(range(low, high + 1))


def waiting(c):
    n = c["months"]
    feed.require(c["id"] == "STRICT" and n == feed.MONTHS, "горизонт")
    books = {}
    for key in feed.BOOKS:
        levels = c["net"][key]
        feed.require(len(levels) == n + 1, "длина")
        waits = _waits(levels)
        books[key] = {"horizons": {str(h): _horizon(levels, waits, h) for h in feed.HORIZONS}}

    pairs = {}
    for pair in feed.PAIRS:
        left, right = (books[k]["horizons"] for k in pair.split("-"))
        pairs[pair] = {
            "sign12": _sign(left["12"]["no_return"], right["12"]["no_return"]),
            "possible_signs": {h: _possible(left[h], right[h]) for h in left},
        }
    return {"status": "OK", "n": n, "books": books, "pairs": pairs}


def _panel(result, annual):
    rows = []
    for h in feed.HORIZONS:
        for key in feed.BOOKS:
            row = result["books"][key]["horizons"][str(h)]
            bounds = (str(row["lower"]) if row["lower"] == row["upper"]
                      else f"от {row['lower']} до {row['upper']}")
            rows.append([key, str(h), f"{row['no_return']} из {row['eligible']}",
                         str(row["end_below"]), str(row["fell_again"]), bounds])
    counts = annual["no_return"]
    return {
        "title": "Сколько входов оставались без возврата к исходному капиталу?",
        "answer": (f"Из {annual['eligible']} входов с полным годом наблюдений капитал "
                   f"не вернулся к уровню входа в {counts['H']} случаях у H, "
                   f"в {counts['B']} у B и в {counts['M']} у M"),
        "columns": ["Счет", "Срок, мес.", "Без возврата из полных", "Ниже в конце, входов",
                    "Снова ниже, входов", f"Без возврата из {result['n']}"],
        "rows": rows,
        "note": ("Касание уровня входа считается возвратом. Снова ниже - часть входов "
                 "с убытком в конце полного срока. В последнем столбце одно число означает "
                 "совпадение границ с учетом неполных сроков"),
    }


def study():
    c, = feed.cases()
    result = waiting(c)
    annual = {
        "eligible": result["books"]["H"]["horizons"]["12"]["eligible"],
        "no_return": {key: book["horizons"]["12"]["no_return"]
                      for key, book in result["books"].items()},
        "limit": "Полные сроки 12 месяцев на общей истории. Будущий возврат у открытых входов неизвестен",
    }
    return {"cases": {"STRICT": result}, "summary": annual, "panel": _panel(result, annual)}
