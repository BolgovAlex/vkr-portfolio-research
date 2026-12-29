"""Привязка месяцев к дневным закрытиям и сравнение архивных книг"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from math import prod
from pathlib import Path
from hashlib import sha256

from exclusions import CRITERIA, classify, exclusion_minima, leave_one, log_bp


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
COUNTS = dict(zip(YEARS, (253, 254, 253), strict=True))
MONTHS = tuple(range(1, 13))
BASE = "a3ec951c215cd1f6594c767f945606b6074690cc"
R95 = Path("research/hq_reviews/r95")
DAYS = Path("research/hq_reviews/r94/shared/days.csv")
PANEL = ("year", "pair", "status", "reason", "mean_bp", "dd_diff_q", "monthly_dd_diff_q",
         "left_positive_months", "left_negative_months", "equal_months")


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def verify_inputs(root):
    path = R95 / "sol_2.sha256"
    need((root / path).is_file(), str(path), "Опись отсутствует", "UNKNOWN")
    result = {}
    for line in (root / path).read_text(encoding="utf-8").splitlines():
        checksum, name = line.split(maxsplit=1)
        file = root / name
        need(file.is_file(), name, "Нет закрепленного входа", "UNKNOWN")
        need(sha256(file.read_bytes()).hexdigest() == checksum, name, "Хеш входа расходится")
        result[name] = checksum
    return result


def read_table(path):
    with path.open(newline="", encoding="utf-8") as file:
        yield from csv.DictReader(file)


def as_date(text, key):
    try:
        value = date.fromisoformat(text)
    except (ValueError, TypeError) as error:
        raise Issue("STOP", key, "Неверная дата") from error
    need(text == value.isoformat(), key, "Дата вне формата ISO")
    return text


def positive(text, key):
    need(text not in (None, "", "UNKNOWN"), key, "Нет обязательной оценки NAV", "UNKNOWN")
    try:
        value = Fraction(text)
    except (ValueError, ZeroDivisionError) as error:
        raise Issue("STOP", key, "Неверная запись NAV") from error
    need(value > 0, key, "NAV должен быть положительным")
    return value



def index_inputs(daily, months):
    books = defaultdict(dict)
    for row in daily:
        year, model = row["year"], row["model"]
        key = f"{year}/{model}/{row['date']}"
        need(year in YEARS and model in MODELS, key, "Строка вне разрешенной сетки")
        day = as_date(row["date"], key)
        need(day[:4] == year or day == f"{int(year)-1}-12-31", key, "Дата из другого старта")
        book = books[year, model]
        try:
            need(day not in book, key, "Дубликат закрытия")
            book[day] = positive(row["nav_usd"], key)
        except Issue as error:
            book[day] = error
    windows = {}
    for row in months:
        year, model = row["year"], row["model"]
        key = f"{year}/{model}/{row['month']}"
        need(year in YEARS and model in MODELS and row["month"] in tuple(map(str, MONTHS)),
             key, "Строка вне месячной сетки")
        index = (year, model, int(row["month"]))
        windows[index] = Issue("STOP", key, "Дубликат месяца") if index in windows else row
    return books, windows


@dataclass(frozen=True)
class Calendar:
    dates: tuple[str, ...]
    month_spans: dict[int, tuple[int, int]]


def calendar_for(year, books):
    dates = tuple(sorted(set().union(*(books[year, model].keys() for model in MODELS))))
    need(len(dates) == COUNTS[year], year, "Не совпало число дат полного года",
         "UNKNOWN" if len(dates) < COUNTS[year] else "STOP")
    need(dates[0] == f"{int(year)-1}-12-31" and dates[-1] == f"{year}-12-31",
         year, "Начальная или конечная граница года расходится")
    last = {int(when[5:7]): i for i, when in enumerate(dates) if i}
    need(tuple(last) == MONTHS, year, "Отсутствует календарный месяц", "UNKNOWN")
    return Calendar(dates, {m: (last[m-1] if m > 1 else 0, last[m]) for m in MONTHS})


def take(source, key, scope):
    value = source.get(key)
    if isinstance(value, Issue):
        raise value
    need(value is not None, f"{scope}/{key}", "Отсутствует строка", "UNKNOWN")
    return value


@dataclass(frozen=True)
class Month:
    start: str
    end: str
    start_nav: Fraction
    end_nav: Fraction
    transitions: int

    @property
    def growth(self):
        return self.end_nav / self.start_nav


def validated_month(year, model, month, grid, values, controls):
    key = f"{year}/{model}"
    row = take(controls, (year, model, month), "months")
    a, b = grid.month_spans[month]
    head, tail = grid.dates[a], grid.dates[b]
    need(row["start"] == head and row["end"] == tail and row["transitions"] == str(b - a),
         f"{key}/{month}", "Границы, дубли или число переходов месяца расходятся с дневной шкалой")
    all_days = [take(values, when, key) for when in grid.dates[a:b+1]]
    need(all_days[0] == positive(row["start_nav_usd"], f"{key}/{month}/start")
         and all_days[-1] == positive(row["end_nav_usd"], f"{key}/{month}/end"),
         f"{key}/{month}", "Оценка на границе месяца расходится с дневной")
    return Month(head, tail, all_days[0], all_days[-1], b - a)


@dataclass(frozen=True)
class Drawdown:
    loss: Fraction
    peak: str | None
    trough: str | None
    peak_nav: Fraction | None
    trough_nav: Fraction | None


def drawdown(points):
    """Первое самое глубокое дно, последняя дата равного пика"""
    peak = points[0]
    best = Drawdown(Fraction(0), None, None, None, None)
    for day, value in points:
        if value >= peak[1]:
            peak = (day, value)
        loss = 1 - Fraction(value, peak[1])
        if loss > best.loss:
            best = Drawdown(loss, peak[0], day, peak[1], value)
    return best


def capture(action):
    try:
        return action()
    except Issue as error:
        return error


def status_of(values):
    problems = [error for error in values if isinstance(error, Issue)]
    if not problems:
        return dict(status="OK", reason="")
    status = "STOP" if any(problem.status == "STOP" for problem in problems) else "UNKNOWN"
    return dict(status=status, reason=" | ".join(dict.fromkeys(f"{e.key} - {e}" for e in problems)))


def book_drawdowns(year, model, grid, values, spans):
    key = f"{year}/{model}"
    daily = capture(lambda: drawdown([(day, take(values, day, key)) for day in grid.dates]))
    failed = next((error for error in spans if isinstance(error, Issue)), None)
    if failed is None:
        sampled = [(spans[0].start, spans[0].start_nav), *((m.end, m.end_nav) for m in spans)]
        monthly = drawdown(sampled)
        dates = [when for when, _ in sampled]
    else:
        dates, monthly = [], failed
    row = dict(year=year, model=model, **status_of((daily, monthly)))
    for name, result in (("daily", daily), ("monthly", monthly)):
        row.update({f"{name}_{field}": amount for field, amount in zip(
            ("dd_q", "peak", "trough", "peak_nav_usd", "trough_nav_usd"),
            (result.loss, result.peak, result.trough, result.peak_nav, result.trough_nav)
            if isinstance(result, Drawdown) else (None,) * 5, strict=True)})
    row.update(underestimate_q=None, daily_peak_sampled=None, daily_trough_sampled=None,
               sampled_before_daily_trough=None, sampled_after_daily_trough=None)
    if isinstance(daily, Drawdown) and isinstance(monthly, Drawdown):
        need(daily.loss >= monthly.loss, key, "Просадка по редким датам превысила дневную")
        row["underestimate_q"] = daily.loss - monthly.loss
        if daily.trough is not None:
            row.update(daily_peak_sampled=int(daily.peak in dates), daily_trough_sampled=int(daily.trough in dates),
                       sampled_before_daily_trough=max((when for when in dates if when <= daily.trough), default=None),
                       sampled_after_daily_trough=min((when for when in dates if when >= daily.trough), default=None))
    return row


def close_anchors(year, model, grid, values):
    key = f"{year}/{model}"
    start = take(values, grid.dates[0], key)
    need(start == 100_000, key, "Неверный стартовый капитал")
    return take(values, grid.dates[-1], key) / start


def month_key(year, pair, month, grid):
    a, b = grid.month_spans[month]
    return dict(year=year, pair=pair, month=month, start=grid.dates[a], end=grid.dates[b], transitions=b-a)


def pair_results(year, a, b, grid, book_spans, annual, drawdowns):
    pair = f"{a}-{b}"
    key = dict(year=year, pair=pair)
    statuses = [*book_spans[a], *book_spans[b], annual[a], annual[b]]
    dd = drawdowns[a], drawdowns[b]
    comparison = dict(key, **status_of(statuses), mean_bp=None,
                      dd_diff_q=difference(dd, "daily_dd_q"), monthly_dd_diff_q=difference(dd, "monthly_dd_q"),
                      left_positive_months=None, left_negative_months=None, equal_months=None)
    for item in dd:
        if item["status"] != "OK":
            statuses.append(Issue(item["status"], f"{year}/{item['model']}/dd", item["reason"]))
    comparison.update(**status_of(statuses), annual_ratio_q=None, annual_log_diff_bp=None,
                      monthly_product_q=None, telescope_status="UNKNOWN", known_months=0,
                      sign=None, vs_positive_delta=None, vs_negative_delta=None)
    if not isinstance(annual[a], Issue) and not isinstance(annual[b], Issue):
        direct = annual[a] / annual[b]
        comparison.update(annual_ratio_q=direct, annual_log_diff_bp=log_bp(direct))
    rows, ratios = [], []
    for m, left, right in zip(MONTHS, book_spans[a], book_spans[b], strict=True):
        row = dict(month_key(year, pair, m, grid), **status_of((left, right)),
                   left_growth_q=None if isinstance(left, Issue) else left.growth,
                   right_growth_q=None if isinstance(right, Issue) else right.growth,
                   ratio_q=None, diff_bp=None, sign=None)
        if isinstance(left, Month) and isinstance(right, Month):
            ratio = left.growth / right.growth
            ratios.append(ratio)
            row.update(ratio_q=ratio, diff_bp=log_bp(ratio), sign=classify(ratio, 1)["SIGN"])
        rows.append(row)
    comparison["known_months"] = len(ratios)
    if len(ratios) != 12 or comparison["annual_ratio_q"] is None:
        untested = [dict(key, criterion=rule, status=comparison["status"], reason=comparison["reason"])
                    for rule in CRITERIA]
        return comparison, rows, untested, []
    combined = prod(ratios)
    if combined != comparison["annual_ratio_q"]:
        comparison.update(status="STOP", reason="Месячное произведение расходится с годовым отношением",
                          monthly_product_q=combined, telescope_status="STOP")
        untested = [dict(key, criterion=rule, status=comparison["status"], reason=comparison["reason"])
                    for rule in CRITERIA]
        return comparison, rows, untested, []
    relation = classify(combined, 12)
    comparison.update(mean_bp=log_bp(combined, 12), monthly_product_q=combined, telescope_status="OK",
                      sign=relation["SIGN"], vs_positive_delta=relation["POS_DELTA"], vs_negative_delta=relation["NEG_DELTA"],
                      left_positive_months=sum(r > 1 for r in ratios), left_negative_months=sum(r < 1 for r in ratios),
                      equal_months=sum(r == 1 for r in ratios))
    with localcontext(prec=75):
        delta = abs(sum(row["diff_bp"] for row in rows) - comparison["annual_log_diff_bp"])
    need(delta < Decimal("1e-64"), f"{year}/{pair}", "Логарифмы не телескопируются")
    for row, alternative in zip(rows, leave_one(ratios, combined), strict=True):
        row.update(alternative)
    sensitivity, witnesses = exclusion_minima(ratios)
    return comparison, rows, [dict(key, **r) for r in sensitivity], [dict(key, **r) for r in witnesses]


def difference(rows, column):
    a, b = (row[column] for row in rows)
    return a - b if a is not None and b is not None else None


def yearly_range(panel):
    for a, b in PAIRS:
        pair = f"{a}-{b}"
        rows = [r for r in panel if r["pair"] == pair and r["mean_bp"] is not None]
        if not rows:
            yield dict(pair=pair, years=0, status="UNKNOWN")
            continue
        low = min(rows, key=lambda row: row["annual_ratio_q"])
        high = max(rows, key=lambda row: row["annual_ratio_q"])
        with localcontext(prec=75):
            mean = sum(r["mean_bp"] for r in rows) / len(YEARS) if len(rows) == len(YEARS) else None
        yield dict(pair=pair, years=len(rows), status="OK" if mean is not None else "UNKNOWN",
                   equal_year_mean_bp=mean, min_year_mean_bp=low["mean_bp"], max_year_mean_bp=high["mean_bp"],
                   min_year=low["year"], max_year=high["year"])


def build(daily, months):
    tapes, controls = index_inputs(daily, months)
    tables = dict(panel=[], months=[], drawdowns=[], sensitivity=[], witnesses=[])
    for year in YEARS:
        grid = capture(lambda: calendar_for(year, tapes))
        if isinstance(grid, Issue):
            for a, b in PAIRS:
                key = dict(year=year, pair=f"{a}-{b}", **status_of((grid,)))
                tables["panel"].append(key)
                tables["months"].extend(dict(key, month=m) for m in MONTHS)
                tables["sensitivity"].extend(dict(key, criterion=rule) for rule in CRITERIA)
            continue
        books, annual, drawdowns = {}, {}, {}
        for model in MODELS:
            source = tapes[year, model]
            books[model] = [capture(lambda: validated_month(year, model, m, grid, source, controls)) for m in MONTHS]
            annual[model] = capture(lambda: close_anchors(year, model, grid, source))
            drawdowns[model] = book_drawdowns(year, model, grid, source, books[model])
            tables["drawdowns"].append(drawdowns[model])
        for a, b in PAIRS:
            row, monthly, sensitivity, witnesses = pair_results(year, a, b, grid, books, annual, drawdowns)
            tables["panel"].append(row)
            tables["months"].extend(monthly)
            tables["sensitivity"].extend(sensitivity)
            tables["witnesses"].extend(witnesses)
    tables["across_years"] = list(yearly_range(tables["panel"]))
    return tables


def calculate(root):
    hashes = verify_inputs(root)
    tables = build(read_table(root / DAYS), read_table(root / R95 / "shared/months.csv"))
    return tables, hashes
