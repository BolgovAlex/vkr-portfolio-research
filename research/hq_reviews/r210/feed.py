"""R210. Входы к трем отдельным разделам отчета об исполнении"""

import csv, json
from pathlib import Path
from r204 import feed as demo
from r209 import feed as prev
from r209.feed import CENT, USD, BOOKS, PAIRS, LEVELS, FIRST_SCENARIO, require

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
START = 100000 * USD
BUFFERS = (0, 10, 25, 50, 100)
INPUTS = tuple(
    "research/hq_reviews/" + n
    for n in (
        "r186/acceptance/output/by_case.csv",
        "r204/feed.py",
        *(f"r204/shared/{s}.json" for s in ("plans", "queues", "responses", "endings")),
        "r205/shared/plans.json",
        "r207/acceptance/output/tasks.csv",
        "r208/shared/days.json",
        "r209/feed.py",
        "r209/shared/observed.json",
        "r209/acceptance/output/levels.csv",
        "r209/acceptance/output/summary.csv",
    )
)


def _table(n):
    with (ROOT / INPUTS[n]).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def market():
    """Одна сессия Nasdaq. Поля CSV возвращаются строками"""
    return _table(0), _table(7)


def examples():
    """Условные исполнения, оценки и права для шага TEST"""
    return list(demo.cases())


def packets():
    """Закрытые исторические пакеты с запасами по общей сетке"""
    return json.loads((HERE / "shared/packets.json").read_bytes())


def cases():
    yield from packets()


def comparison(pair):
    """Только годовой прирост и ухудшение в пределах исходных лимитов"""
    key = pair + "/ALL"
    current = prev.case(prev.load(), pair, prev.ALL)
    levels = {int(x["bp"]): x for x in _table(11) if x["id"] == key}
    (summary,) = (x for x in _table(12) if x["id"] == key)
    require(
        tuple(levels) == LEVELS and int(summary["delta"]) == current["delta"],
        "годовое сравнение",
    )
    return dict(current, threshold=summary["price_bp"], levels=levels)


def reserve_per_share(order):
    """Миллионные доли USD на одну акцию покупателя"""
    return order["limit"] * (CENT + prev.FEE)
