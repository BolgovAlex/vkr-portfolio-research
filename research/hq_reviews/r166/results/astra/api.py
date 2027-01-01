"""Допустимые радиусы для неизменного пакета R166"""

from fractions import Fraction

from r166 import feed


def _corners(row, p, mode, h):
    """Минимум каждого запаса в своем углу, без объединения разных выпусков"""
    total = row["U"]
    base = p["B"]
    yield p["before"]
    yield p["after"]
    low = base - h * total
    for q, z, w in zip(p["q"], row["z"], row["w"], strict=True):
        yield w * low - q * z
    high = base + h * total
    yield feed.STOCK * high - p["K"] - (1 + h) * total
    for cap, goal in row["frozen"]:
        alpha = goal if mode == "TARGET" else feed.ISSUE
        mixed = base + h * cap - h * (total - cap)
        yield alpha * mixed - cap * (1 + h)


def _radius(row, p, mode):
    """Пересечение отрезков по значениям каждого запаса на концах [0,1]"""
    left = _corners(row, p, mode, feed.ZERO)
    right = _corners(row, p, mode, feed.ONE)
    limit = feed.ONE
    for a, b in zip(left, right, strict=True):
        if a < 0:
            return None
        if b < 0:
            limit = min(limit, a / (a - b))
    return limit


def bounds(rows):
    """Сравнение TARGET и LIMIT на фиксированном пакете для одного процента"""
    result = {
        book: {
            mode: {
                str(bp): dict(n=0, passed=0, actions=0, buys=0, rejected_zero=0, touch=0, lost=0)
                for bp in feed.BPS
            }
            for mode in feed.MODES
        }
        for book in feed.BOOKS
    }
    for row in rows:
        p = row["plans"][feed.PRIMARY]
        radii = {mode: _radius(row, p, mode) for mode in feed.MODES}
        target, limit = radii["TARGET"], radii["LIMIT"]
        feed.require(
            target is None or (limit is not None and target <= limit),
            "STOP - нарушена вложенность допусков",
        )
        for mode, radius in radii.items():
            feed.require(radius == feed.radius(row, p, mode), "STOP - расхождение радиусов")
            for bp in feed.BPS:
                h = Fraction(bp, 10000)
                passed = radius is not None and h <= radius
                cell = result[row["book"]][mode][str(bp)]
                cell["n"] += 1
                cell["passed"] += int(passed)
                cell["actions"] += int(passed and p["action"])
                cell["buys"] += int(passed and p["P"] > 0)
                cell["rejected_zero"] += int(radius is None)
                cell["touch"] += int(passed and radius == h)
                cell["lost"] += int(radius is not None and not passed)
    return result
