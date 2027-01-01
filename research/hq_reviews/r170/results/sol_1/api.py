"""Проверка риска после продаж и на отрезках двух платежей"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r170 import feed


STATUS_KEYS = {status: status.lower() for status in feed.STATES}
ADMITTED = ("PROP", "ALLOC")


def _es(paths, state):
    return feed.risk(paths, state["y"]) + state["fee"]


def _check_paid_endpoints(paths, book, sales_es):
    p, d = book["chosen"], book["d"]
    first = feed.partial(book, p)
    feed.require(
        sum(p, feed.ZERO) == book["U"] and first["cash"] >= 0,
        "Касса первого платежа",
    )
    first_es = _es(paths, first) if book["U"] > 0 else sales_es
    if p == d:
        final, final_es = first, first_es
    else:
        final = feed.partial(book, d)
        final_es = _es(paths, final)
    feed.require(final["final_cash"] >= 0 and final["y"] == book["z"], "Касса после зачисления")
    feed.require(first_es <= feed.BUDGET and final_es <= feed.BUDGET, "Риск концов платежей")


def bridges(rows):
    """Сохранить статусы входа и посчитать гарантию двух пропорциональных отрезков"""
    result = {
        name: dict(
            active=0, prop=0, alloc=0, stop=0, unknown=0, staged=0,
            after_sales=0, exposed=0, whole_segments=0, stage_exposed=0,
        )
        for name in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        paths = row["paths"]
        for name, counts in result.items():
            book = row["books"][name]
            status = book["status"]
            counts["active"] += 1
            counts[STATUS_KEYS[status]] += 1
            sold = feed.partial(book, (feed.ZERO,) * len(book["d"]))
            feed.require(sold["cash"] >= 0, "Касса после продаж")
            sales_es = _es(paths, sold)
            sales_pass = sales_es <= feed.BUDGET
            counts["after_sales"] += sales_pass

            if status in ADMITTED:
                _check_paid_endpoints(paths, book, sales_es)
                staged = 0 < book["U"] < book["P"]
                counts["staged"] += staged
                counts["exposed"] += not sales_pass
                counts["stage_exposed"] += staged and not sales_pass
                # Выпуклость замыкает оба отрезка, если проходит и состояние после продаж
                counts["whole_segments"] += sales_pass
    return result
