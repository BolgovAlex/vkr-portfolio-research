"""Статическая сверка состава NAV, просадок и версий R70"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from fractions import Fraction
from typing import NamedTuple


YEARS = {2019: 253, 2020: 254, 2021: 253}
MODELS = ("H", "B", "M")
PAIRS = (("B", "M"), ("B", "H"), ("H", "M"))
DOLLARS = Decimal(100_000)
ARCHIVE_FIELDS = ("nav_usd", "settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
CURRENT_FIELDS = ("nav_micro", "cash_micro", "pending_micro", "rights_micro", "stock_micro")
NAMES = ("nav", "cash", "pending", "rights", "stock")
COMMON_END = date(2020, 12, 30)


class Finding(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.details = {"status": status, "key": key, "reason": reason}


def check(condition, key, reason, status="STOP"):
    if not condition:
        raise Finding(status, key, reason)


def number(raw, key):
    check(raw not in (None, "", "UNKNOWN", "ABSENT"), key, "Нет значения", "UNKNOWN")
    try:
        value = Decimal(raw)
    except ArithmeticError as error:
        raise Finding("STOP", key, "Некорректное число") from error
    check(value.is_finite(), key, "Число должно быть конечным")
    return value


def count(raw, key):
    value = number(raw, key)
    check(value >= 0 and value == value.to_integral_value(), key, "Ожидается неотрицательное целое")
    return int(value)


def day(raw, key):
    check(raw not in (None, "", "UNKNOWN"), key, "Нет даты", "UNKNOWN")
    try:
        value = date.fromisoformat(raw)
    except ValueError as error:
        raise Finding("STOP", key, "Некорректная дата") from error
    check(value.isoformat() == raw, key, "Дата должна быть в формате YYYY-MM-DD")
    return value


def pct(ratio):
    scaled = Fraction(ratio) * 100
    return format(Decimal(scaled.numerator) / Decimal(scaled.denominator), ".12f")


class Balance(NamedTuple):
    nav: Decimal
    cash: Decimal
    pending: Decimal
    rights: Decimal
    stock: Decimal

    def residual(self):
        return self.nav - sum(self[1:])


START = Balance(DOLLARS, DOLLARS, Decimal(0), Decimal(0), Decimal(0))


def sequence(rows, field, key):
    dates = tuple(day(row.get(field), f"{key}/{field}/{i}") for i, row in enumerate(rows, 1))
    for prev, cur in zip(dates, dates[1:]):
        check(prev < cur, f"{key}/{cur}", "Повтор даты или нарушение порядка")
    return dates


def check_size(size, expected, key):
    check(size >= expected, key, "Не хватает дат", "UNKNOWN")
    check(size == expected, key, "Лишние даты")


def balance_of(row, fields, key, *, micro=False):
    values = tuple(number(row.get(field), f"{key}/{field}") for field in fields)
    if micro:
        check(all(value == value.to_integral_value() for value in values), key, "Нецелые микродоллары")
        values = tuple(value.scaleb(-6) for value in values)
    check(values[0] > 0 and all(value >= 0 for value in values[1:]), key, "Некорректный остаток счета")
    return Balance(*values)


@dataclass(frozen=True)
class Drawdown:
    peak: int
    trough: int
    recovery: int | None
    depth: Fraction


def drawdowns(values):
    """Равный пик обновляет начало, равный минимум оставляет первое дно"""
    episodes = []
    peak = trough = 0
    for current in range(1, len(values)):
        if values[current] >= values[peak]:
            if trough != peak:
                depth = Fraction(values[peak] - values[trough]) / Fraction(values[peak])
                episodes.append(Drawdown(peak, trough, current, depth))
            peak = trough = current
        elif values[current] < values[trough]:
            trough = current
    if trough != peak:
        depth = Fraction(values[peak] - values[trough]) / Fraction(values[peak])
        episodes.append(Drawdown(peak, trough, None, depth))
    return episodes


def episode_fields(episode, dates):
    peak, trough, recovery = episode.peak, episode.trough, episode.recovery
    observed_end = recovery if recovery is not None else len(dates) - 1
    return {
        "drawdown_pct": pct(episode.depth), "peak_date": dates[peak], "trough_date": dates[trough],
        "recovery_status": "RECOVERED" if recovery is not None else "UNKNOWN",
        "recovery_date": dates[recovery] if recovery is not None else "UNKNOWN",
        "peak_to_trough_sessions": trough - peak,
        "peak_to_recovery_sessions": recovery - peak if recovery is not None else "UNKNOWN",
        "trough_to_recovery_sessions": recovery - trough if recovery is not None else "UNKNOWN",
        "peak_to_recovery_days": (dates[recovery] - dates[peak]).days if recovery is not None else "UNKNOWN",
        "observed_to_date": dates[observed_end], "observed_peak_sessions": observed_end - peak,
    }


@dataclass
class Book:
    summary: dict
    path: dict
    signals: tuple
    episodes: list
    problems: list

    @property
    def max_drawdown(self):
        return max((episode.depth for episode in self.episodes), default=Fraction(0))


def position_counts(rows, signals, key):
    seen = set()
    counts = defaultdict(int)
    for row in rows:
        stamp = day(row.get("signal"), f"{key}/positions/signal")
        sid = row.get("security_id")
        field = f"{key}/positions/{stamp}/{sid}"
        check(sid not in (None, ""), field, "Нет ключа выпуска", "UNKNOWN")
        check(stamp in signals and (stamp, sid) not in seen, field, "Позиция вне сигнала или повтор ключа")
        check(count(row.get("position"), field) > 0, field, "Ожидается положительный остаток выпуска")
        seen.add((stamp, sid))
        counts[stamp] += 1
    return counts


def audit_book(year, model, daily, signals, positions, source, control):
    key = f"{year}/{model}"
    dates = sequence(daily, "date", f"{key}/daily")
    stamps = sequence(signals, "signal", f"{key}/signals")
    check_size(len(dates), YEARS[year], f"{key}/daily")
    check((dates[0], dates[-1]) == (date(year - 1, 12, 31), date(year, 12, 31)),
          key, "Границы отличаются от зафиксированного старта и конца")
    check_size(len(stamps), 12, f"{key}/signals")
    check(stamps[0] == dates[0] and set(stamps) <= set(dates[:-1]), f"{key}/signals", "Неверные даты сигналов")
    source_status = source.get("status")
    check(source_status == control.get("source_status") and source_status in ("complete", "ABSENT"),
          key, "Конфликт статуса архива")
    check((control.get("first"), control.get("last")) == (str(dates[0]), str(dates[-1]))
          and count(control.get("dates"), key) == len(dates) and count(control.get("signals"), key) == len(stamps),
          key, "Опись расходится с датами или числом строк")
    for field, expected in (("summary_sessions", len(dates)), ("accounting_independent_daily_nav_marks", len(dates)),
                            ("accounting_independent_signal_batches", len(stamps))):
        check(count(source.get(field), f"{key}/{field}") == expected, key, "Календарь расходится со сводкой")

    path = {stamp: balance_of(row, ARCHIVE_FIELDS, f"{key}/{stamp}") for stamp, row in zip(dates, daily)}
    check(path[dates[0]] == START, key, "Нет отдельного старта со 100 000 USD в кассе")
    end = path[dates[-1]]
    problems = []

    def record(stamp, field, difference):
        if difference:
            problems.append({"status": "STOP", "key": f"{key}/{stamp}/{field}", "date": stamp, "difference": difference})

    residuals = [balance.residual() for balance in path.values()]
    for stamp, residual in zip(dates, residuals):
        record(stamp, "NAV_minus_components_usd", residual)
    daily_count = {stamp: count(row.get("position_count"), f"{key}/{stamp}/position_count")
                   for stamp, row in zip(dates, daily)}
    holdings = position_counts(positions, set(stamps), key)
    signal_errors, position_errors = [], []
    for stamp, row in zip(stamps, signals):
        for field, amount in zip(ARCHIVE_FIELDS[:4], path[stamp][:4]):
            delta = number(row.get(field), f"{key}/{stamp}/{field}") - amount
            signal_errors.append(abs(delta))
            record(stamp, f"signal_{field}", delta)
        delta_positions = holdings[stamp] - daily_count[stamp]
        position_errors.append(abs(delta_positions))
        record(stamp, "signal_position_count", delta_positions)
    for field, amount in (("summary_terminal_nav_usd", end.nav), ("accounting_terminal_nav_usd", end.nav),
                          ("accounting_ending_receivables_usd", end.rights),
                          ("accounting_ending_unsettled_sales_usd", end.pending)):
        record(dates[-1], field, number(source.get(field), f"{key}/{field}") - amount)
    problems.sort(key=lambda issue: issue["date"])

    episodes = drawdowns(tuple(balance.nav for balance in path.values()))
    worst = max(episodes, key=lambda episode: episode.depth, default=None)
    summary = {
        "year": year, "model": model, "status": "STOP" if problems else "OK",
        "archive_source_status": source_status, "first_date": dates[0], "last_date": dates[-1],
        "marks": len(dates), "transitions": len(dates) - 1, "signals": len(stamps), "signal_position_rows": len(positions),
        "max_abs_nav_residual_usd": max(map(abs, residuals)),
        "max_abs_signal_delta_usd": max(signal_errors), "max_abs_signal_position_count_delta": max(position_errors),
        "first_problem": problems[0]["key"] if problems else "", "first_problem_delta": problems[0]["difference"] if problems else "",
        "start_nav_usd": path[dates[0]].nav, **{f"end_{field}_usd": val for field, val in zip(NAMES, end)},
        "net_return_pct": pct(Fraction(end.nav - DOLLARS) / Fraction(DOLLARS)),
        "episodes": len(episodes), "open_episodes": sum(episode.recovery is None for episode in episodes),
    }
    if worst is not None:
        summary.update(episode_fields(worst, dates))
    else:
        summary.update(drawdown_pct=pct(0), recovery_status="NOT_APPLICABLE")
    return Book(summary, path, stamps, episodes, problems)


def common_calendar(books, year):
    keys = [(year, model) for model in MODELS]
    check(all(key in books for key in keys), str(year), "Нет всех трех книг", "UNKNOWN")
    first = books[keys[0]]
    dates = tuple(first.path)
    check(all(tuple(books[key].path) == dates and books[key].signals == first.signals for key in keys[1:]),
          str(year), "Даты оценок или сигналов различаются между книгами")
    check(all(books[key].summary["status"] == "OK" for key in keys), str(year), "Есть расхождение в учете книги")
    return [{"year": year, "date": stamp, "ordinal": i, "signal": int(stamp in first.signals)}
            for i, stamp in enumerate(dates)]


def sign(value):
    return "positive" if value > 0 else "negative" if value < 0 else "zero"


def pair_row(year, left, right, a, b):
    end = a.summary["last_date"]
    delta = [x - y for x, y in zip(a.path[end], b.path[end])]
    check(delta[0] == sum(delta[1:]), f"{year}/{left}-{right}", "Разрыв NAV не равен сумме вкладов")
    gap = a.max_drawdown - b.max_drawdown
    return {
        "year": year, "pair": f"{left}-{right}", "last_date": end,
        **{f"delta_{field}_usd": val for field, val in zip(NAMES, delta)},
        "nav_sign": sign(delta[0]), "return_gap_pp": pct(Fraction(delta[0]) / Fraction(DOLLARS)),
        "left_drawdown_pct": pct(a.max_drawdown), "right_drawdown_pct": pct(b.max_drawdown),
        "drawdown_gap_pp": pct(gap), "drawdown_gap_sign": sign(gap),
        "within_plus_5pp": "YES" if gap <= Fraction(5, 100) else "NO",
    }


def current_path(rows, model):
    key = f"R68/{model}"
    dates = sequence(rows, "date", key)
    check_size(len(dates), 253, key)
    check(dates[0] == date(2019, 12, 31) and dates[-1] == COMMON_END, key, "Неверное окно R68")
    path = {stamp: balance_of(row, CURRENT_FIELDS, f"{key}/{stamp}", micro=True) for stamp, row in zip(dates, rows)}
    check(path[dates[0]] == START, key, "Старт R68 расходится с начальным счетом")
    for stamp, balance in path.items():
        check(balance.residual() == 0, f"{key}/{stamp}", "Дисбаланс компонент R68")
    return path


def compare_versions(archive, current, model):
    dates = tuple(stamp for stamp in archive if stamp <= COMMON_END)
    check(dates == tuple(current), f"2020/{model}/versions", "Даты версий расходятся, общее окно не подтверждено")
    end = date(2020, 12, 31)
    results = []
    for i, field in enumerate(NAMES):
        deltas = {stamp: archive[stamp][i] - current[stamp][i] for stamp in dates}
        nonzero = next((stamp for stamp in dates if deltas[stamp]), None)
        peak = max(dates, key=lambda stamp: abs(deltas[stamp]))
        row = {
            "year": 2020, "model": model, "field": field, "common_marks": len(dates),
            "nonzero_marks": sum(delta != 0 for delta in deltas.values()),
            "first_nonzero_date": nonzero if nonzero is not None else "NONE",
            "first_nonzero_delta_usd": deltas[nonzero] if nonzero is not None else "NOT_APPLICABLE",
            "max_abs_delta_usd": abs(deltas[peak]),
        }
        for label, stamp in (("first", dates[0]), ("max", peak), ("last", dates[-1])):
            row.update({f"{label}_date": stamp, f"{label}_archive_usd": archive[stamp][i],
                        f"{label}_r68_usd": current[stamp][i], f"{label}_delta_usd": deltas[stamp]})
        row.update(archive_only_date=end, archive_only_usd=archive[end][i],
                   archive_only_change_usd=archive[end][i] - archive[dates[-1]][i],
                   r68_on_archive_only_date_status="UNKNOWN")
        results.append(row)
    return results
