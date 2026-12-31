"""Среднее сокращение и проверка опоры восстанавливаемых остатков"""

from fractions import Fraction
from itertools import combinations_with_replacement

from r145 import feed
from r145.results.sol_4.analysis import SCENARIOS

EPS = Fraction(1, 10**10)
MIN_SUPPORT = 5


def _rare(values):
    count = 0
    for v in values:
        count += abs(v) > EPS
        if count >= MIN_SUPPORT:
            return False
    return count != 0


def _compatible(values, references):
    for ref in references:
        for sign in (-1, 1):
            if _rare(x + sign * y for x, y in zip(values, ref, strict=True)):
                return False
    for a, b in combinations_with_replacement(references, 2):
        for i, j in ((-1, -1), (-1, 1), (1, -1), (1, 1)):
            if _rare(x + i * y + j * z for x, y, z in zip(values, a, b, strict=True)):
                return False
    return True


def publish_cut(values, dates, references=()):
    support = sum(abs(v) > EPS for v in values)
    result = {"mean_cut_pp": None, "cut_support": support, "cut_status": "LOW_SUPPORT"}
    if support >= MIN_SUPPORT:
        if _compatible(values, references):
            result.update(mean_cut_pp=round(float(100 * sum(values, feed.ZERO) / dates), 8), cut_status="OK")
        else:
            result["cut_status"] = "DIFFERENCE_WITHHELD"
    return result


def _stock(row, name):
    plan = row[name] if name == "raw" else row[name]["plan"]
    return feed.ZERO if plan is None else plan["stock"]


def _known(cases, include):
    """Отмечаем старые сводные базы и вклады смежных разделов"""
    full = {
        name: tuple(_stock(case["source"], name) for case in cases) for name in ("raw", "guard", "flat")
    }
    full["incoming"] = tuple(sum(c["source"]["c"], c["source"]["e"]) for c in cases)
    sources = []
    dates = sum(include)
    for name, vector in full.items():
        sources.extend((vector, tuple(v if ok else feed.ZERO for v, ok in zip(vector, include, strict=True))))
        denominator = (sum(c["source"][name]["plan"] is not None for c in cases)
                       if name in ("guard", "flat") else len(cases))
        if denominator and dates != denominator:
            ratio = Fraction(dates, denominator)
            sources.append(tuple(v * ratio for v in vector))
    for name in ("raw", "flat"):
        paired = tuple(
            case["source"]["guard"]["plan"] is not None
            and (name == "raw" or case["source"][name]["plan"] is not None)
            for case in cases
        )
        vector = tuple(x - y if ok else feed.ZERO for x, y, ok in zip(full[name], full["guard"], paired, strict=True))
        sources.append(vector)
        if sum(paired) and sum(paired) != dates:
            ratio = Fraction(dates, sum(paired))
            sources.append(tuple(v * ratio for v in vector))
    return {v: None for v in sources if sum(abs(x) > EPS for x in v) >= MIN_SUPPORT}


def investment_release(books):
    # Один и тот же календарь для всех строк открытой таблицы
    include = tuple(
        all(case["scenarios"][rate][0]["plan"] is not None for case in group for rate in SCENARIOS)
        for group in zip(*(books[b] for b in feed.BOOKS), strict=True)
    )
    dates = sum(include)
    references = {}
    for cases in books.values():
        references.update(_known(cases, include))
    result = {}
    # Сначала конечный контраст, порядок не зависит от результатов
    for rate in reversed(SCENARIOS):
        for book, cases in books.items():
            values = tuple(
                case["source"]["guard"]["plan"]["stock"] - case["scenarios"][rate][0]["plan"]["stock"]
                if ok else feed.ZERO for case, ok in zip(cases, include, strict=True)
            )
            release = publish_cut(values, dates, tuple(references))
            result[book, rate] = {"investment_months": dates, **release}
            if release["cut_status"] == "OK":
                references[values] = None
    return result
