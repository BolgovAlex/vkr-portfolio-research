"""Границы из описи штаба и статическое сравнение архивных траекторий"""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from drawdown import Point, Summary, join_orders, recovery, running_peaks, summarize


BASE = "d514967cf24541b1e4406b4f94a77ce922c656c6"
R91 = Path("research/hq_reviews/r91")
ARCHIVE = Path("research/hq_reviews/r70/archive/daily.csv")
WINDOWS = R91 / "shared/windows.csv"
YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
WINDOW_ORDER = ("YEAR", "CORE", *map(str, range(13)))
VARIANTS = ("CORE", "OPEN_CORE", "CORE_TAIL", "YEAR")
SCREEN_COLUMNS = ("year", "window", "start", "end", "model", "start_usd", "end_usd",
                  "max_drawdown_pct", "peak_date", "trough_date", "recovery_date")
DAILY_COLUMNS = ("year", "date", "model", "nav_usd")
DAILY_COUNT = 2280


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def validate_hashes(root):
    manifest = root / R91 / "sol_2.sha256"
    require(manifest.is_file(), str(R91 / "sol_2.sha256"), "Опись отсутствует", "UNKNOWN")
    hashes = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        source = root / file
        require(source.is_file(), file, "Закрепленный вход отсутствует", "UNKNOWN")
        require(sha256(source.read_bytes()).hexdigest() == expected, file, "Хеш входа расходится с описью")
        hashes[file] = expected
    return hashes


def table(path):
    with path.open(encoding="utf-8", newline="") as source:
        yield from csv.DictReader(source)


def iso(value, key):
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise Refusal("STOP", key, "Неверная дата") from error
    require(day.isoformat() == value, key, "Дата вне формата ISO")
    return day


def nav(value, key):
    require(value not in ("", None), key, "NAV отсутствует", "UNKNOWN")
    try:
        number = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Refusal("STOP", key, "Неверная запись NAV") from error
    require(number > 0, key, "NAV должен быть положительным")
    return number


@dataclass(frozen=True)
class Segment:
    first: Point
    last: Point
    transitions: int


def load_sessions(root):
    books = defaultdict(list)
    for row in table(root / ARCHIVE):
        year, model = row["year"], row["model"]
        key = f"{year}/{model}/{row['date']}"
        require(year in YEARS and model in MODELS, key, "Чужой год или книга")
        point = Point(iso(row["date"], key), nav(row["nav_usd"], key))
        require(point.day.year == int(year) or point.day == date(int(year) - 1, 12, 31),
                key, "Закрытие за пределами старта")
        book = books[year, model]
        require(not book or book[-1].day < point.day, key, "Повтор или перестановка даты")
        book.append(point)
    require(sum(map(len, books.values())) == DAILY_COUNT, "daily", "Архив не содержит 2280 закрытий")
    for year in YEARS:
        dates = [tuple(point.day for point in books[year, model]) for model in MODELS]
        require(dates[0] and dates[0] == dates[1] == dates[2], year, "Дневные сетки книг расходятся")
    return books


def load_segments(root):
    windows = {}
    for row in table(root / WINDOWS):
        year, model, number = row["year"], row["model"], row["period"]
        key = f"{year}/{number}/{model}"
        require(year in YEARS and model in MODELS and number in WINDOW_ORDER[2:], key, "Чужой период или книга")
        index = (year, model, int(number))
        require(index not in windows, key, "Повтор периода")
        kind = "opening" if number == "0" else "closing" if number == "12" else "complete"
        require(row["kind"] == kind, key, "Вид периода не согласован с номером")
        first = Point(iso(row["start"], key), nav(row["start_usd"], key))
        last = Point(iso(row["end"], key), nav(row["end_usd"], key))
        transitions = row["transitions"]
        require(first.day < last.day and transitions.isascii() and transitions.isdecimal()
                and int(transitions) > 0, key, "Неверные границы или число переходов")
        windows[index] = Segment(first, last, int(transitions))
    result = {}
    for year in YEARS:
        for model in MODELS:
            for number in range(13):
                require((year, model, number) in windows, f"{year}/{number}/{model}",
                        "Нет строки периода", "UNKNOWN")
            result[year, model] = [windows[year, model, number] for number in range(13)]
        calendar = [tuple((item.first.day, item.last.day, item.transitions) for item in result[year, model])
                    for model in MODELS]
        require(calendar[0] == calendar[1] == calendar[2], year, "Границы периодов книг расходятся")
    return result


def segment_slices(points, segments, key):
    require(points and len(segments) == 13, key, "Неполный год или опись")
    require(points[0].nav == 100_000, key, "Год начинается с иного капитала")
    cursor = 0
    bounds = []
    for number, segment in enumerate(segments):
        end = cursor + segment.transitions
        require(end < len(points) and points[cursor] == segment.first and points[end] == segment.last,
                f"{key}/{number}", "Граница, NAV или число переходов расходится с архивом")
        bounds.append((cursor, end))
        cursor = end
    require(cursor == len(points) - 1, key, "За последней границей остались несверенные закрытия")
    return bounds


@dataclass(frozen=True)
class Window:
    summary: Summary
    recovered: date | None
    transitions: int

    @property
    def recovery_status(self) -> str:
        if self.summary.worst is None:
            return "NO_DRAWDOWN"
        return "OK" if self.recovered is not None else "UNKNOWN"


def make_window(points):
    stats = summarize(points)
    return Window(stats, recovery(stats.worst, points), len(points) - 1)


def window_fields(year, model, name, window):
    data = window.summary
    return dict(year=year, window=name, start=data.first.day, end=data.last.day, model=model,
                start_usd=data.first.nav, end_usd=data.last.nav, max_drawdown_pct=100 * data.loss,
                peak_date=data.worst.peak.day if data.worst else None,
                trough_date=data.worst.trough.day if data.worst else None, recovery_date=window.recovered)


def extrema_fields(year, model, name, window):
    data = window.summary
    return dict(window_fields(year, model, name, window), transitions=window.transitions,
                local_max_usd=data.high.nav, last_max_date=data.high.day,
                local_min_usd=data.low.nav, first_min_date=data.low.day,
                peak_usd=data.worst.peak.nav if data.worst else None,
                trough_usd=data.worst.trough.nav if data.worst else None,
                growth_usd=data.last.nav - data.first.nav,
                growth_pct=100 * (data.last.nav / data.first.nav - 1),
                recovery_status=window.recovery_status,
                reason="NOT_OBSERVED_WITHIN_WINDOW" if window.recovery_status == "UNKNOWN" else "")


def capital_rows(year, model, points, core_start, core_end):
    first_year, first_core = points[0], points[core_start]
    by_core = dict(running_peaks(points[core_start:core_end + 1]))
    for point, peak in running_peaks(points):
        core_peak = by_core.get(point)
        yield dict(year=year, date=point.day, model=model, nav_usd=point.nav,
                   year_change_usd=point.nav - first_year.nav,
                   year_change_pct=100 * (point.nav / first_year.nav - 1),
                   year_running_peak_usd=peak.nav, year_drawdown_pct=100 * (1 - point.nav / peak.nav),
                   core_change_usd=point.nav - first_core.nav if core_peak else None,
                   core_change_pct=100 * (point.nav / first_core.nav - 1) if core_peak else None,
                   core_running_peak_usd=core_peak.nav if core_peak else None,
                   core_drawdown_pct=100 * (1 - point.nav / core_peak.nav) if core_peak else None,
                   core_status="OK" if core_peak else "OUTSIDE_CORE")


def join_rows(year, model, name, window, sections):
    low_estimate = max(part.loss for part in sections)
    direct = window.summary
    for mode, combined in join_orders(sections).items():
        require(combined == direct, f"{year}/{model}/{name}/{mode}", "Склейка расходится с дневным рядом")
        yield dict(window_fields(year, model, name, window), method=mode, parts=len(sections),
                   max_local_drawdown_pct=100 * low_estimate,
                   underestimate_pp=100 * (direct.loss - low_estimate), status="OK")


def run_book(year, model, points, segments):
    bounds = segment_slices(points, segments, f"{year}/{model}")
    individual = [make_window(points[a:b + 1]) for a, b in bounds]
    parts = [window.summary for window in individual]
    core_start, core_end = bounds[1][0], bounds[11][1]
    core = make_window(points[core_start:core_end + 1])
    yearly = make_window(points)
    windows = {"YEAR": yearly, "CORE": core} | dict(zip(WINDOW_ORDER[2:], individual, strict=True))
    variants = dict(CORE=core, OPEN_CORE=make_window(points[:core_end + 1]),
                    CORE_TAIL=make_window(points[core_start:]), YEAR=yearly)
    joins = [*join_rows(year, model, "YEAR", yearly, parts),
             *join_rows(year, model, "CORE", core, parts[1:12])]
    return windows, variants, list(capital_rows(year, model, points, core_start, core_end)), joins


def boundary_effects(variants):
    rows = []
    for year in YEARS:
        losses = {name: {model: variants[year, model][name].summary.loss for model in MODELS}
                  for name in VARIANTS}
        for model in MODELS:
            core, opening, tail, year_loss = (losses[name][model] for name in VARIANTS)
            ranks = {f"{name.lower()}_rank": 1 + sum(loss < group[model] for loss in group.values())
                     for name, group in losses.items()}
            rows.append(dict(year=year, model=model, core_drawdown_pct=100 * core,
                             open_core_drawdown_pct=100 * opening, core_tail_drawdown_pct=100 * tail,
                             year_drawdown_pct=100 * year_loss, opening_delta_pp=100 * (opening - core),
                             tail_delta_pp=100 * (tail - core), both_delta_pp=100 * (year_loss - core),
                             interaction_pp=100 * (year_loss - opening - tail + core), **ranks))
    return rows


def calculate(root):
    hashes = validate_hashes(root)
    books, segments = load_sessions(root), load_segments(root)
    windows, variants, capital, joined = {}, {}, [], []
    for year in YEARS:
        for model in MODELS:
            key = year, model
            windows[key], variants[key], rows, joins = run_book(year, model, books[key], segments[key])
            capital.extend(rows)
            joined.extend(joins)
    model_order = {model: index for index, model in enumerate(MODELS)}
    capital.sort(key=lambda row: (row["year"], row["date"], model_order[row["model"]]))
    screen, extrema = [], []
    for year in YEARS:
        for name in WINDOW_ORDER:
            for model in MODELS:
                window = windows[year, model][name]
                screen.append(window_fields(year, model, name, window))
                extrema.append(extrema_fields(year, model, name, window))
    daily = [{field: row[field] for field in DAILY_COLUMNS} for row in capital]
    return dict(screen=screen, daily=daily, capital=capital, extrema=extrema,
                boundary=boundary_effects(variants), joins=joined, hashes=hashes)
