"""Средние на общем календаре с проверкой опоры раскрываемых остатков"""

from fractions import Fraction
from itertools import combinations_with_replacement

from r146 import feed
from r146.results.sol_4.api import GRID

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


def publish(values, dates, references=()):
    support = sum(abs(v) > EPS for v in values)
    result = {"mean_pp": None, "support": support, "status": "LOW_SUPPORT"}
    if support >= MIN_SUPPORT:
        if _compatible(values, references):
            result.update(mean_pp=round(float(100 * sum(values, feed.ZERO) / dates), 8), status="OK")
        else:
            result["status"] = "DIFFERENCE_WITHHELD"
    return result


def _prior(case):
    """Базы открытых разностей R145 на том же сохраненном сигнале"""
    row = case["row"]
    legacy = feed.old.protect(row, max(row["due"], row["remaining"]), 3, 0)["plan"]
    flat = feed.old.protect(row, feed.KEEP, 3, 0)["plan"]
    raw = sum(row["x"], feed.ZERO)
    values = {"raw_stock": raw, "cap_stock": row["cap"]["stock"]}
    if legacy is not None:
        values["raw_minus_protection"] = raw - legacy["stock"]
        if flat is not None:
            values["flat_minus_protection"] = flat["stock"] - legacy["stock"]
        for bp in GRID:
            wipe = case["steps"][bp]["wipe"]["plan"]
            if wipe is not None:
                values[f"prior_cut_{bp}"] = legacy["stock"] - wipe["stock"]
    return values


def _references(books, include, dates):
    references = {}
    for cases in books.values():
        old = [_prior(case) for case in cases]
        keys = sorted({key for ref in old for key in ref})
        for key in keys:
            vector = tuple(ref.get(key, feed.ZERO) for ref in old)
            matched = tuple(v if ok else feed.ZERO for v, ok in zip(vector, include, strict=True))
            n = sum(key in ref for ref in old)
            possible = [vector, matched]
            if n and n != dates:
                possible.append(tuple(v * Fraction(dates, n) for v in vector))
            references.update((v, None) for v in possible if sum(abs(x) > EPS for x in v) >= MIN_SUPPORT)
    return references


def release(books):
    include = tuple(
        all(case["steps"][bp][model]["plan"] is not None for case in group for bp in GRID for model in ("guard", "wipe"))
        for group in zip(*(books[b] for b in feed.BOOKS), strict=True)
    )
    dates = sum(include)
    references = _references(books, include, dates)

    def expose(values):
        stats = publish(values, dates, tuple(references))
        if stats["status"] == "OK":
            references[values] = None
        return stats

    stock = {}
    split = []
    # Приоритет конечной ценовой проверки не зависит от результата
    for book, cases in books.items():
        for arm in ("now", "exit"):
            values = tuple(
                case["steps"][GRID[-1]]["loss"][arm] if ok else feed.ZERO
                for case, ok in zip(cases, include, strict=True)
            )
            split.append({"book": book, "slip_bp": GRID[-1], "price_percent": GRID[-1] / 100,
                          "stage": arm, "common_months": dates, **expose(values)})

    for bp in reversed(GRID):
        for book, cases in books.items():
            cut, returned = [], []
            for case, ok in zip(cases, include, strict=True):
                if ok:
                    step = case["steps"][bp]
                    shield = step["guard"]["plan"]["stock"]
                    cut.append(case["row"]["guard"]["stock"] - shield)
                    returned.append(shield - step["wipe"]["plan"]["stock"])
                else:
                    cut.append(feed.ZERO)
                    returned.append(feed.ZERO)
            first, second = expose(tuple(cut)), expose(tuple(returned))
            stock[book, bp] = {
                "common_months": dates, **{f"cut_{k}": v for k, v in first.items()},
                **{f"vs_wipe_{k}": v for k, v in second.items()},
            }
    return stock, split
