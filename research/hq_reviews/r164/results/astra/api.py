"""Сравнение гарантированного масштаба по сигналам R164"""

from r164 import feed


def _counts(entries, bp):
    delayed = larger = smaller = both = full_equal = 0
    for e in entries:
        plans = e["plans"]
        split = plans[bp]["split"]
        gap = split["A"] - plans[bp]["wait"]["A"]
        delayed += int(e["delayed"])
        larger += int(gap > feed.EPS)
        smaller += int(gap < -feed.EPS)
        both += int(split["first"] > feed.EPS and split["D"] > feed.EPS)
        full_equal += int(abs(split["A"] - plans[0]["split"]["A"]) <= feed.EPS)
    return dict(delayed=delayed, larger=larger, smaller=smaller,
                both=both, full_equal=full_equal)


def scale(rows) -> dict:
    """Все даты, включая выходы и отсутствие переноса покупок"""
    rows = tuple(rows)
    return {
        book: {
            str(bp): _counts((r["books"][book] for r in rows), bp)
            for bp in feed.BPS
        }
        for book in feed.BOOKS
    }
