"""Проверки отказа первой покупки и оплаты второй по измененной цене"""

from fractions import Fraction

from r170 import feed


_SHIFTS = (1, 10, 100)


def _second_short(available, remaining, bp):
    price_factor = 1 + Fraction(bp, 10000)
    return (1 + feed.F) * price_factor * remaining > available


def _breaches(book, paths, purchases):
    state = feed.partial(book, purchases)
    return feed.risk(paths, state["y"]) + state["fee"] > feed.BUDGET


def _omit_largest(purchases):
    # max сохраняет первый индекс среди равных максимумов
    index = max(range(len(purchases)), key=purchases.__getitem__)
    return purchases[:index] + (feed.ZERO,) + purchases[index + 1:]


def _summarize(rows):
    result = {
        name: {
            **dict.fromkeys(("active", "prop", "alloc", "stop", "unknown", "staged",
                             "omitted", "breaches", "endpoint_safe"), 0),
            "short": {str(bp): 0 for bp in _SHIFTS},
        }
        for name in feed.BOOKS
    }
    details = {
        name: dict.fromkeys(("no_purchase", "full_first", "second_only",
                             "proportional_breaches", "omission_only"), 0)
        for name in feed.BOOKS
    }
    for row in rows:
        if not row["ready"]:
            continue
        paths = row["paths"]
        for name, summary in result.items():
            book = row["books"][name]
            status = book["status"]
            summary["active"] += 1
            summary[status.lower()] += 1
            if status not in ("PROP", "ALLOC"):
                continue

            first, total = book["U"], book["P"]
            purchases = tuple(book["chosen"])
            if not 0 <= first <= total or sum(purchases, feed.ZERO) != first:
                raise ValueError("Невязка первого платежа")
            extra = details[name]
            summary["staged"] += 0 < first < total
            extra["no_purchase"] += total == 0
            extra["full_first"] += 0 < first == total
            extra["second_only"] += first == 0 < total

            if first > 0:
                omitted = _omit_largest(purchases)
                breach = _breaches(book, paths, omitted)
                summary["omitted"] += 1
                summary["breaches"] += breach
                if breach and any(omitted):
                    sold_only = (feed.ZERO,) * len(purchases)
                    summary["endpoint_safe"] += not _breaches(book, paths, sold_only)

                retained_share = sum(omitted, feed.ZERO) / first
                proportional = tuple(v * retained_share for v in purchases)
                prop_breach = breach if proportional == omitted else _breaches(book, paths, proportional)
                extra["proportional_breaches"] += prop_breach
                extra["omission_only"] += breach and not prop_breach

            if first < total:
                payment = feed.partial(book, purchases)
                available = payment["cash"] + payment["due"]
                for bp in _SHIFTS:
                    summary["short"][str(bp)] += _second_short(available, total - first, bp)
    return result, details


def execution(rows):
    """Счетчики общей сборки R170 по исходным книгам"""
    result, _ = _summarize(rows)
    return result
