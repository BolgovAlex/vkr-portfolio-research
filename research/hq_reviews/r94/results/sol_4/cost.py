"""Точные пороги доплаты на уже записанных номиналах"""

from dataclasses import dataclass, replace
from fractions import Fraction

ZERO = Fraction(0)
BP = 10_000
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
AXES = ("UNIFORM", "BUY_ONLY", "SELL_ONLY")


def q(value):
    return str(value) if value is not None else ""


def decimal(value, places=12):
    return format(value, f".{places}f") if value is not None else ""


def bp(rate):
    return decimal(BP * rate if rate is not None else None)


def sign(value):
    if value is None:
        return ""
    return "+" if value > 0 else "-" if value < 0 else "0"


@dataclass(frozen=True)
class Book:
    growth: Fraction
    buy: Fraction
    sell: Fraction

    @property
    def turnover(self):
        return self.buy + self.sell

    def slope(self, axis: str) -> Fraction:
        return {"UNIFORM": self.turnover, "BUY_ONLY": self.buy, "SELL_ONLY": self.sell}[axis]

    def value(self, buy_rate, sell_rate):
        return self.growth - buy_rate * self.buy - sell_rate * self.sell


@dataclass(frozen=True)
class Crossing:
    case: str
    upper: Fraction | None
    crossing: Fraction | None = None
    raw_crossing: Fraction | None = None


def capital_upper(books: tuple[Book, ...], axis: str) -> Fraction | None:
    if any(book.growth <= 0 for book in books):
        return ZERO
    return min((book.growth / book.slope(axis) for book in books if book.slope(axis) > 0), default=None)


def crossing(left: Book, right: Book, axis: str = "UNIFORM") -> Crossing:
    upper = capital_upper((left, right), axis)
    if upper == 0:
        return Crossing("NO_POSITIVE_CAPITAL", ZERO)
    gap = left.growth - right.growth
    delta = left.slope(axis) - right.slope(axis)
    if delta == 0:
        return Crossing("COINCIDENT" if gap == 0 else "PARALLEL_ORDER", upper)
    root = gap / delta
    if root < 0:
        return Crossing("NEGATIVE_CROSSING", upper, raw_crossing=root)
    if upper is not None and root >= upper:
        return Crossing("AT_CAPITAL_LIMIT" if root == upper else "ABOVE_CAPITAL_LIMIT", upper, raw_crossing=root)
    if root == 0:
        return Crossing("TIE_AT_ZERO", upper, ZERO, ZERO)
    return Crossing("LEADER_SWITCH", upper, root, root)


@dataclass(frozen=True)
class Span:
    low: Fraction = ZERO
    high: Fraction | None = None
    low_closed: bool = True
    high_closed: bool = False

    def clip(self, base: Fraction, slope: Fraction, strict: bool):
        """Пересечение с base + slope × t >= 0 или > 0"""

        if slope == 0:
            return self if base > 0 or (base == 0 and not strict) else None
        cut = -base / slope
        result = self
        if slope > 0:
            if cut > self.low:
                result = replace(self, low=cut, low_closed=not strict)
            elif cut == self.low:
                result = replace(self, low_closed=self.low_closed and not strict)
        else:
            if self.high is None or cut < self.high:
                result = replace(self, high=cut, high_closed=not strict)
            elif cut == self.high:
                result = replace(self, high_closed=self.high_closed and not strict)
        if result.high is not None and (
            result.low > result.high or
            (result.low == result.high and not (result.low_closed and result.high_closed))
        ):
            return None
        return result


@dataclass(frozen=True)
class Line:
    buy_base: Fraction
    buy_dir: Fraction
    sell_base: Fraction
    sell_dir: Fraction

    def point(self, t):
        return self.buy_base + self.buy_dir * t, self.sell_base + self.sell_dir * t


def _clip_line(line, left, right):
    constraints = [
        (line.buy_base, line.buy_dir, False),
        (line.sell_base, line.sell_dir, False),
    ]
    for book in (left, right):
        constraints.append((
            book.value(line.buy_base, line.sell_base),
            -(book.buy * line.buy_dir + book.sell * line.sell_dir),
            True,
        ))
    span = Span()
    for base, slope, strict in constraints:
        span = span.clip(base, slope, strict)
        if span is None:
            return None
    return span


def equality_line(left, right):
    gap = left.growth - right.growth
    buy, sell = left.buy - right.buy, left.sell - right.sell
    if left.growth <= 0 or right.growth <= 0:
        return "NO_POSITIVE_CAPITAL", None, None
    if buy == sell == 0:
        return ("COINCIDENT_AREA" if gap == 0 else "PARALLEL_ORDER"), None, None
    if sell != 0:
        line = Line(ZERO, Fraction(1), gap / sell, -buy / sell)
    else:
        line = Line(gap / buy, ZERO, ZERO, Fraction(1))
    span = _clip_line(line, left, right)
    if span is None:
        return "NO_ADMISSIBLE_EQUALITY", line, None
    kind = "RAY" if span.high is None else "POINT" if span.high == span.low else "SEGMENT"
    return kind, line, span


def rankings(books, c):
    values = {name: book.value(c, c) for name, book in books.items()}
    groups = ["=".join(name for name, value in values.items() if value == v)
              for v in sorted(set(values.values()), reverse=True)]
    return groups[0], ">".join(groups)


def leader_regimes(books):
    """Точки всех парных равенств и открытые участки общей области"""

    upper = capital_upper(tuple(books.values()), "UNIFORM")
    if upper == 0:
        return upper, []
    events = {ZERO: []}
    permanent = []
    for left, right in PAIRS:
        result = crossing(books[left], books[right])
        name = f"{left}-{right}"
        if result.case == "COINCIDENT":
            permanent.append(name)
        c = result.crossing
        if c is not None and (upper is None or c < upper):
            events.setdefault(c, []).append(name)
    cuts = sorted(events)
    result = []
    for index, c in enumerate(cuts):
        c_next = cuts[index + 1] if index + 1 < len(cuts) else upper
        leaders, order = rankings(books, c)
        ties = [*events[c], *permanent]
        leading_names = leaders.split("=")
        top_ties = [pair for pair in ties if all(name in leading_names for name in pair.split("-"))]
        losing_ties = [pair for pair in ties if pair not in top_ties]
        before = result[-1]["leaders"] if result else ""
        witness = (c + c_next) / 2 if c_next is not None else c + 1
        after, after_order = rankings(books, witness)
        result.append({
            "kind": "POINT", "lower_q": q(c), "upper_q": q(c), "witness_q": q(c),
            "lower_closed": 1, "upper_closed": 1, "leaders": leaders, "ranking": order,
            "leaders_left": before, "leaders_right": after,
            "leader_switch": int(bool(before) and before != after),
            "top_ties": "|".join(top_ties), "lower_rank_ties": "|".join(losing_ties),
        })
        result.append({
            "kind": "OPEN_INTERVAL", "lower_q": q(c), "upper_q": q(c_next), "witness_q": q(witness),
            "lower_closed": 0, "upper_closed": 0, "leaders": after, "ranking": after_order,
            "leaders_left": "", "leaders_right": "", "leader_switch": 0,
            "top_ties": "", "lower_rank_ties": "",
        })
    return upper, result
