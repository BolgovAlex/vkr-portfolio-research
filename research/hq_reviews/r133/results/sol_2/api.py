"""Интерфейс счета для команд history и date R133"""

from r133 import feed
from r133.results.sol_2.replay import _stream


def walk(root, through, after):
    """Отдать сохраненный счет с первого сигнала по запрошенную дату"""
    if through not in feed.DAYS or type(after) is not bool:
        raise ValueError("Нужны дата сигнала R133 и логический параметр after")
    n = feed.DAYS.index(through) + 1
    grid = tuple(zip(feed.DAYS[:n], feed.CALENDAR[1:n + 1], strict=True))
    yield from _stream(root, grid, after)


def history(root) -> dict:
    """Открытая сводка четырех книг по месяцам и годам без частных строк"""
    from r133.results.sol_2.analytics import collect

    summary, _, _ = collect(walk(root, feed.LAST, True))
    return summary
