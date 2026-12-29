"""Три оценки просадки на одних архивных закрытиях"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
STEPS = {"2019": 252, "2020": 253, "2021": 252}
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
BPS = (0, 10, 50, 100, 500)
FEES = (0, 3, 5, 10, 25, 50)
MAX_BP = 500
BP = 10_000
TOLERANCE = Fraction(1, 20)
INITIAL = 100_000_000_000
AMOUNTS = ("cash", "sales", "rights", "stocks")


@dataclass(frozen=True)
class Close:
    date: str
    nav: Fraction | None
    cash: Fraction | None
    sales: Fraction | None
    rights: Fraction | None
    stocks: Fraction | None

    @property
    def components(self):
        return (self.cash, self.sales, self.rights, self.stocks)


@dataclass(frozen=True)
class ExitValue:
    gross: Fraction | None
    fee: Fraction | None
    net: Fraction | None
    sales_settled: Fraction | None
    value: Fraction | None


@dataclass(frozen=True)
class Point:
    date: str
    value: Fraction | None
    phase: str


@dataclass(frozen=True)
class Drawdown:
    depth: Fraction
    peak: Point
    trough: Point


@dataclass(frozen=True)
class OnceCurve:
    original: Fraction
    at_zero: Fraction
    slope: Fraction

    @property
    def root(self):
        return (self.original - self.at_zero) / self.slope if self.slope else None

    def depth(self, b):
        return max(self.original, self.at_zero + self.slope * b)


def require(condition, key):
    if not condition:
        raise ValueError(f"{key} - нарушена целостность архива")


def optional(row, name):
    return Fraction(row[name]) if row[name] != "" else None


def read_csv(path, key):
    result = {}
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            item = key(row)
            require(item not in result, (path.name, item))
            result[item] = row
    return result


def read_close(row, key):
    when = row["date"]
    require(date.fromisoformat(when).isoformat() == when, (*key, "date"))
    close = Close(when, optional(row, "nav_micro"), *(optional(row, f"{name}_micro") for name in AMOUNTS))
    require(all(v is None or v >= 0 for v in (close.nav, *close.components)), (*key, "nonnegative"))
    if close.nav is not None and None not in close.components:
        require(close.nav == sum(close.components), (*key, "components"))
    return close


def read_archive(shared):
    end = read_csv(shared / "end.csv", lambda r: (r["year"], r["model"], int(r["b"]), int(r["f"])))
    days = read_csv(shared / "days.csv", lambda r: (r["year"], r["model"], r["date"]))
    books = defaultdict(list)
    for (year, model, when), row in sorted(days.items()):
        books[(year, model)].append(read_close(row, (year, model, when)))
    keys = {(y, m) for y in YEARS for m in MODELS}
    require(books.keys() == keys, "days/books")
    require(end.keys() == {(*k, b, f) for k in keys for b in BPS for f in FEES}, "end/grid")
    for year in YEARS:
        dates = [v.date for v in books[(year, "H")]]
        require(dates[0] == f"{int(year)-1}-12-31" and dates[-1] == f"{year}-12-31"
                and len(dates) == STEPS[year] + 1 and all(d[:4] == year for d in dates[1:]), (year, "calendar"))
        for model in MODELS:
            history = books[(year, model)]
            first = history[0]
            require([v.date for v in history] == dates and first.nav in (None, INITIAL)
                    and first.cash in (None, INITIAL)
                    and all(v in (None, 0) for v in (first.sales, first.rights, first.stocks)), (year, model, "start"))
    return books, end


def exit_value(close, b, f):
    """Поступления условны, комиссия взимается с уменьшенного номинала"""
    if close.stocks is None:
        return ExitValue(None, None, None, None, None)
    gross = close.stocks * Fraction(BP - b, BP)
    fee = gross * Fraction(f, BP)
    net = gross - fee
    settled = close.cash + close.sales + net if close.cash is not None and close.sales is not None else None
    value = settled + close.rights if settled is not None and close.rights is not None else None
    return ExitValue(gross, fee, net, settled, value)


def end_check(close, exit_, row, key):
    other = read_close(row, (*key, "end"))
    require(other.date == close.date, (*key, "end_date"))
    actual = (close.nav, *close.components, exit_.gross, exit_.fee, exit_.net, exit_.value)
    published = (other.nav, *other.components, *(optional(row, name) for name in
                 ("gross_micro", "fee_micro", "net_micro", "value_micro")))
    require(all(a is None or p is None or a == p for a, p in zip(actual, published, strict=True)), (*key, "end_value"))
    return "UNKNOWN" if None in (*actual, *published) else "OK"


def drawdown(points):
    """Строгое обновление оставляет раннее дно, затем ранний пик"""
    if not points or any(p.value is None for p in points):
        return None
    peak = points[0]
    require(peak.value > 0, "positive_start")
    worst = Drawdown(Fraction(0), peak, peak)
    for point in points:
        if point.value > peak.value:
            peak = point
        depth = 1 - point.value / peak.value
        if depth > worst.depth:
            worst = Drawdown(depth, peak, point)
    return worst


def comparison(points, history, b, f, reference):
    original = drawdown(points)
    terminal = exit_value(history[-1], b, f)
    status = end_check(history[-1], terminal, reference, (reference["year"], reference["model"], b, f))
    exit_point = Point(history[-1].date, terminal.value, "EXIT")
    once = drawdown([*points, exit_point])
    terminal_drawdown = None
    if original is not None and terminal.value is not None:
        peak = max(points, key=lambda p: p.value)
        terminal_drawdown = 1 - terminal.value / peak.value
        expected = Drawdown(terminal_drawdown, peak, exit_point) if terminal_drawdown > original.depth else original
        if once != expected:
            raise AssertionError("Сканирование и аналитическая формула расходятся")
    series_points = [Point(row.date, exit_value(row, b, f).value, "ALTERNATIVE") for row in history]
    series = drawdown(series_points)
    return original, once, series, terminal_drawdown, terminal, status


def once_curve(points, close, f):
    original = drawdown(points)
    w0 = exit_value(close, 0, f).value
    if original is None or w0 is None:
        return None
    maximum = max(p.value for p in points)
    return OnceCurve(original.depth, 1 - w0 / maximum,
                     close.stocks * Fraction(BP - f, BP * BP) / maximum)


def threshold(curve):
    """Инфимум внутри [0,500] и признак прохождения в самой границе"""
    if curve is None:
        return dict(status="UNKNOWN", state="UNKNOWN", equality_b=None, infimum_b=None,
                    attained=None, first_integer_b=None)
    root = curve.root
    if curve.at_zero > curve.original:
        state, infimum, attained, integer = "ALL", Fraction(0), True, 0
    elif root is None or root >= MAX_BP:
        state, infimum, attained, integer = "EMPTY", None, None, None
    else:
        state, infimum, attained, integer = "STRICT", root, False, root.numerator // root.denominator + 1
    return dict(status="OK", state=state, equality_b=root, infimum_b=infimum,
                attained=attained, first_integer_b=integer)


def limit_test(gap):
    if gap is None:
        return "UNKNOWN"
    return "PASS" if gap <= TOLERANCE else "FAIL"


def pair_range(left, right):
    """Разность двух максимумов линейной функции и константы"""
    if left is None or right is None:
        return dict(status="UNKNOWN", min_b=None, min_gap=None, max_b=None, max_gap=None,
                    headroom=None, continuous_test="UNKNOWN")
    knots = {Fraction(0), Fraction(MAX_BP)}
    for curve in (left, right):
        if curve.root is not None and 0 < curve.root < MAX_BP:
            knots.add(curve.root)
    values = [(b, left.depth(b) - right.depth(b)) for b in sorted(knots)]
    low = min(values, key=lambda row: row[1])
    high = max(values, key=lambda row: row[1])
    return dict(status="OK", min_b=low[0], min_gap=low[1], max_b=high[0], max_gap=high[1],
                headroom=TOLERANCE-high[1], continuous_test=limit_test(high[1]))
