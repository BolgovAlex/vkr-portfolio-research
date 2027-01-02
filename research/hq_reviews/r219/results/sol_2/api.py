"""Длительность эпизодов ниже максимума на сохраненных счетах STRICT."""

import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r219 import feed


# Порядок месячных глубин из принятой таблицы счетов R215 для STRICT и 3 б.п.
DEPTH_ORDER = ("M", "H", "E", "B")
DEPTH_POSITION = {name: position for position, name in enumerate(DEPTH_ORDER)}


def _scan(series):
    levels = iter(series)
    peak = next(levels)
    run = closed = closed_below = completed_longest = at_least_12 = 0
    below_peak = []
    for level in levels:
        underwater = level < peak
        below_peak.append(underwater)
        if underwater:
            run += 1
        else:
            if run:
                closed += 1
                closed_below += run
                completed_longest = max(completed_longest, run)
                at_least_12 += run >= 12
                run = 0
            peak = level

    open_episode = int(run > 0)
    result = {
        "below": closed_below + run,
        "longest": max(completed_longest, run),
        "open": open_episode,
        "episodes": closed + open_episode,
        "closed": closed,
        "closed_below": closed_below,
        "open_length": run,
        "completed_longest": completed_longest,
        "longest_recovery": completed_longest + 1 if closed else "UNKNOWN",
        "at_least_12": at_least_12 + (run >= 12),
    }
    if not closed:
        result["longest_recovery_reason"] = "нет завершенных эпизодов"
    return result, below_peak


def _sign(left, right):
    return int(left > right) - int(left < right)


def _pair(left, right, books, indicators):
    joint = Counter(zip(indicators[left], indicators[right]))
    return {
        "below_sign": _sign(books[left]["below"], books[right]["below"]),
        "longest_sign": _sign(books[left]["longest"], books[right]["longest"]),
        "r215_depth_sign": _sign(DEPTH_POSITION[left], DEPTH_POSITION[right]),
        "left_only": joint[True, False],
        "right_only": joint[False, True],
        "both": joint[True, True],
        "neither": joint[False, False],
    }


def _order(books, key):
    levels = sorted({book[key] for book in books.values()})
    return [[name for name, book in books.items() if book[key] == level] for level in levels]


def episodes(c):
    """Вернуть только счетчики эпизодов и знаки сравнений для STRICT."""
    try:
        feed.require(c["id"] == "STRICT" and c["months"] == feed.MONTHS, "горизонт")
        series = c["net"]
        if series is None:
            raise KeyError("ряды книг")
        feed.require(isinstance(series, dict), "формат рядов")
        if set(feed.BOOKS) - series.keys():
            raise KeyError("ряд книги")
        feed.require(series.keys() == set(feed.BOOKS), "состав книг")
        books, indicators = {}, {}
        for name in feed.BOOKS:
            row = series[name]
            if row is None:
                raise KeyError("ряд книги")
            feed.require(len(row) == feed.MONTHS + 1 and all(type(value) is int for value in row), "уровни")
            books[name], indicators[name] = _scan(row)

        return {
            "status": "OK",
            "n": c["months"],
            "books": books,
            "pairs": {pair: _pair(*pair.split("-"), books, indicators) for pair in feed.PAIRS},
            "orders": {
                "below": _order(books, "below"),
                "longest": _order(books, "longest"),
                "r215_depth": [[name] for name in DEPTH_ORDER],
            },
        }
    except KeyError:
        return {"status": "UNKNOWN", "reason": "нет части рядов или календаря", "n": 0}
    except (ValueError, TypeError, ArithmeticError):
        return {"status": "STOP", "reason": "противоречие ряда или календаря", "n": 0}


def _panel(result):
    status = result["status"]
    if status == "OK":
        h, m = (result["books"][name]["below"] for name in ("H", "M"))
        answer = f'У H ниже прежнего максимума {h} из {result["n"]} закрытий, у M - {m} закрытий'
        fields = ("below", "closed", "open_length", "longest", "longest_recovery")
        rows = [[name, *(str(book[key]) for key in fields)] for name, book in result["books"].items()]
    else:
        answer = f"Оценка длительности - {status}"
        rows = [[name, *([status] * 5)] for name in feed.BOOKS]
    return {
        "title": "Сколько месяцев капитал оставался ниже прежнего максимума",
        "answer": answer,
        "columns": [
            "Счет", "Закрытия ниже пика, мес.", "Завершенные участки",
            "Открытый участок, мес.", "Дольше всего ниже пика, мес.", "Максимальный срок возврата, мес.",
        ],
        "rows": rows,
        "note": (
            "Знаменатель для доли закрытий равен 270. Наблюдаемая длина открытого участка задает "
            "нижнюю границу срока ожидания. Срок завершенного возврата включает месяц восстановления"
        ),
    }


def study():
    inputs = feed.cases()
    feed.require(len(inputs) == 1, "число случаев")
    result = episodes(inputs[0])
    summary = {"status": result["status"], "n": result["n"]}
    if result["status"] == "OK":
        summary.update(
            below={name: result["books"][name]["below"] for name in ("H", "M")},
            below_vs_depth_opposite=[
                name for name, pair in result["pairs"].items() if pair["below_sign"] * pair["r215_depth_sign"] == -1
            ],
            longest_vs_depth_opposite=[
                name for name, pair in result["pairs"].items() if pair["longest_sign"] * pair["r215_depth_sign"] == -1
            ],
            note="Длительность измерена на закрытиях месяцев, открытый конец цензурирован справа",
        )
    else:
        summary["reason"] = result["reason"]
    return {"cases": {"STRICT": result}, "summary": summary, "panel": _panel(result)}
