"""Применение точного сравнения к двум проекциям R94"""

from collections import defaultdict
import csv
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from trajectory import book_trace, pair_trace, pick_extreme, sign


YEARS = ("2019", "2020", "2021")
MODELS = ("H", "B", "M")
WINDOWS = ("YEAR", "CORE", *map(str, range(13)))
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
COUNTS = dict(zip(YEARS, (253, 254, 253), strict=True))
BASE = "06b0e4cfadb88bb7b57d702f38baad4527b248ab"
R94 = Path("research/hq_reviews/r94")
PANEL_FIELDS = (
    "year", "window", "start", "end", "pair", "status", "dd_left_q", "dd_right_q",
    "max_daily_dd_gap_q", "min_daily_dd_gap_q", "left_behind_days", "right_behind_days",
    "equal_days", "reason",
)


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def verify_inputs(root):
    manifest = root / R94 / "sol_2.sha256"
    need(manifest.is_file(), str(R94 / "sol_2.sha256"), "Опись отсутствует", "UNKNOWN")
    result = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        checksum, name = line.split(maxsplit=1)
        file = root / name
        need(file.is_file(), name, "Нет закрепленного входа", "UNKNOWN")
        need(sha256(file.read_bytes()).hexdigest() == checksum, name, "Хеш входа расходится")
        result[name] = checksum
    return result


def read_table(path):
    with path.open(newline="", encoding="utf-8") as file:
        yield from csv.DictReader(file)


def iso(value, key):
    try:
        date_value = date.fromisoformat(value)
    except (ValueError, TypeError) as error:
        raise Issue("STOP", key, "Неверная дата") from error
    need(date_value.isoformat() == value, key, "Неверный формат даты")
    return value


def nav(value, key):
    need(value not in (None, "", "UNKNOWN"), key, "Отсутствует оценка NAV", "UNKNOWN")
    try:
        q = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise Issue("STOP", key, "Неверная запись суммы") from error
    need(q > 0, key, "NAV должен быть положительным")
    return q


def entries(rows, names, date_field, label):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in names)
        year, model = row["year"], row["model"]
        text = "/".join(key)
        need(year in YEARS and model in MODELS, text, "Строка вне разрешенной сетки")
        if date_field is not None:
            day = iso(row[date_field], text)
            need(day[:4] == year or day == f"{int(year)-1}-12-31", text, "Дата из другого старта")
        else:
            need(row["window"] in WINDOWS, text, "Чужое окно")
        result[key] = Issue("STOP", text, f"Дубликат строки {label}") if key in result else row
    return result


def pair_label(left, right):
    return f"{left}-{right}"


def window_dates(rows, left, right, year, window):
    for model in (left, right, *MODELS):
        row = rows.get((year, window, model))
        if isinstance(row, dict):
            try:
                return iso(row["start"], window), iso(row["end"], window)
            except Issue:
                continue
    return None, None


def one_book(year, window, model, schedule, tape, dates):
    key = f"{year}/{window}/{model}"
    row = schedule.get((year, window, model))
    if isinstance(row, Issue):
        raise row
    need(row is not None, key, "Нет строки окна", "UNKNOWN")
    start, end = (iso(row[name], key) for name in ("start", "end"))
    need(start < end and start in dates and end in dates, key, "Границы окна отсутствуют на шкале")
    if window == "YEAR":
        need(start == dates[0] and end == dates[-1], key, "Неверная граница YEAR")
    select = tuple(day for day in dates if start <= day <= end)
    values = []
    for when in select:
        context = f"{key}/{when}"
        item = tape.get((year, model, when))
        if isinstance(item, Issue):
            raise item
        need(item is not None, context, "Нет строки закрытия", "UNKNOWN")
        values.append(nav(item["nav_usd"], context))
    need(values[0] == nav(row["start_usd"], key) and values[-1] == nav(row["end_usd"], key),
         key, "Крайние NAV расходятся с таблицей окон")
    need(window != "YEAR" or values[0] == 100_000, key, "Неверный начальный капитал года")
    return book_trace(select, values)


def panel_row(year, window, lmodel, rmodel, trace):
    cap, dd, days = trace.capital_gap, trace.dd_gap, trace.dates
    dd_max, dd_min = pick_extreme(dd, True), pick_extreme(dd, False)
    cap_max, cap_min = pick_extreme(cap, True), pick_extreme(cap, False)
    return dict(year=year, window=window, start=days[0], end=days[-1], pair=pair_label(lmodel, rmodel),
                status="OK", dd_left_q=trace.left.depth, dd_right_q=trace.right.depth,
                max_daily_dd_gap_q=dd[dd_max], min_daily_dd_gap_q=dd[dd_min],
                left_behind_days=sum(value < 0 for value in cap), right_behind_days=sum(value > 0 for value in cap),
                equal_days=sum(value == 0 for value in cap), reason="",
                separate_max_dd_gap_q=trace.left.depth - trace.right.depth,
                max_daily_dd_gap_date=days[dd_max], min_daily_dd_gap_date=days[dd_min],
                max_capital_gap_q=cap[cap_max], min_capital_gap_q=cap[cap_min],
                max_capital_gap_date=days[cap_max], min_capital_gap_date=days[cap_min],
                end_capital_gap_q=cap[-1], closes=len(days))


def build(days, windows):
    tape = entries(days, ("year", "model", "date"), "date", "закрытия")
    schedule = entries(windows, ("year", "window", "model"), None, "окна")
    calendars = {year: tuple(sorted({day for y, _, day in tape if y == year})) for year in YEARS}
    books, pairs, errors = {}, {}, {}
    # Направление расчета от YEAR к CORE и только затем к частям
    for window in WINDOWS:
        for year in YEARS:
            dates = calendars[year]
            for model in MODELS:
                key = year, window, model
                try:
                    need(len(dates) == COUNTS[year], "/".join(key), "Общая шкала закрытий неполна",
                         "UNKNOWN" if len(dates) < COUNTS[year] else "STOP")
                    books[key] = one_book(year, window, model, schedule, tape, dates)
                except Issue as error:
                    books[key] = error
    panel = []
    for year in YEARS:
        for window in WINDOWS:
            for a, b in PAIRS:
                label = pair_label(a, b)
                key = year, window, label
                left, right = books[year, window, a], books[year, window, b]
                if isinstance(left, Issue) or isinstance(right, Issue):
                    issues = [row for row in (left, right) if isinstance(row, Issue)]
                    errors[key] = next((row for row in issues if row.status == "STOP"), issues[0])
                elif left.dates != right.dates:
                    errors[key] = Issue("STOP", "/".join(key), "Границы книг на сравнении расходятся")
                else:
                    trace = pair_trace(left, right)
                    pairs[key] = trace
                    panel.append(panel_row(year, window, a, b, trace))
                    continue
                issue = errors[key]
                start, end = window_dates(schedule, a, b, year, window)
                known = {}
                for side, book in (("left", left), ("right", right)):
                    if not isinstance(book, Issue) and (book.dates[0], book.dates[-1]) == (start, end):
                        known[f"dd_{side}_q"] = book.depth
                panel.append(dict(year=year, window=window, start=start, end=end, pair=label,
                                  status=issue.status, reason=f"{issue.key} - {issue}", **known))
    return panel, books, pairs


def at(dates, index):
    return dates[index] if index is not None else None


def daily_rows(pairs):
    for (year, window, pair), trace in pairs.items():
        dates = trace.dates
        for i, when in enumerate(dates):
            yield dict(year=year, window=window, pair=pair, date=when,
                       left_growth_q=trace.left.levels[i], right_growth_q=trace.right.levels[i],
                       capital_gap_q=trace.capital_gap[i],
                       left_peak_date=dates[trace.left.peaks[i]], right_peak_date=dates[trace.right.peaks[i]],
                       left_peak_growth_q=trace.left.levels[trace.left.peaks[i]],
                       right_peak_growth_q=trace.right.levels[trace.right.peaks[i]],
                       dd_left_q=trace.left.drawdowns[i], dd_right_q=trace.right.drawdowns[i],
                       dd_gap_q=trace.dd_gap[i],
                       behind="LEFT" if trace.capital_gap[i] < 0 else "RIGHT" if trace.capital_gap[i] > 0 else "TIE")


def drawdown_rows(books):
    for (year, window, model), data in books.items():
        if isinstance(data, Issue):
            continue
        dates = data.dates
        worst = data.worst
        for episode in data.episodes:
            yield dict(year=year, window=window, model=model, start=dates[episode.first],
                       last_underwater_date=dates[episode.last], peak_date=dates[episode.peak],
                       trough_date=dates[episode.trough], recovery_date=at(dates, episode.recovery),
                       peak_growth_q=data.levels[episode.peak], trough_growth_q=data.levels[episode.trough],
                       drawdown_q=data.drawdowns[episode.trough], is_window_max=int(episode == worst),
                       underwater_closes=episode.last - episode.first + 1,
                       trough_to_recovery_sessions=(episode.recovery - episode.trough
                                                    if episode.recovery is not None else None),
                       peak_to_recovery_sessions=(episode.recovery - episode.peak
                                                  if episode.recovery is not None else None),
                       trough_to_boundary_sessions=(len(dates) - 1 - episode.trough
                                                     if episode.recovery is None else None),
                       recovery_status="OK" if episode.recovery is not None else "UNKNOWN",
                       recovery_reason="" if episode.recovery is not None else "PEAK_NOT_REACHED_IN_WINDOW")


def lag_rows(pairs):
    for (year, window, pair), trace in pairs.items():
        dates = trace.dates
        left, right = pair.split("-")
        for side, model in (("LEFT", left), ("RIGHT", right)):
            episodes = [item for item in trace.lags if item.side == side]
            longest = max(episodes, key=lambda item: item.days, default=None)
            deepest = max(episodes, key=lambda item: abs(trace.capital_gap[item.worst]), default=None)
            for item in episodes:
                gap = trace.capital_gap[item.worst]
                yield dict(year=year, window=window, pair=pair, lagging_model=model, start=dates[item.first],
                           end=dates[item.last], behind_closes=item.days,
                           worst_date=dates[item.worst], shortfall_q=abs(gap), signed_gap_q=gap,
                           left_growth_at_worst_q=trace.left.levels[item.worst],
                           right_growth_at_worst_q=trace.right.levels[item.worst],
                           parity_or_lead_date=at(dates, item.parity_or_lead),
                           strict_lead_date=at(dates, item.strict_lead),
                           exit_kind=("UNKNOWN" if item.parity_or_lead is None else
                                      "TIE" if trace.capital_gap[item.parity_or_lead] == 0 else "LEAD"),
                           sessions_to_exit=(item.parity_or_lead - item.first if item.parity_or_lead is not None else None),
                           sessions_to_strict_lead=(item.strict_lead - item.first if item.strict_lead is not None else None),
                           exit_status="OK" if item.parity_or_lead is not None else "UNKNOWN",
                           strict_recovery_status="OK" if item.strict_lead is not None else "UNKNOWN",
                           exit_reason="" if item.parity_or_lead is not None else "LAG_OPEN_AT_END",
                           strict_reason="" if item.strict_lead is not None else "NO_STRICT_LEAD_IN_WINDOW",
                           is_longest=int(item == longest), is_deepest=int(item == deepest))


def boundary_effects(pairs):
    """Сравнение одного и того же закрытия в годовой и локальной шкале"""
    table, cuts = [], []
    for (year, window, pair), trace in pairs.items():
        annual = pairs.get((year, "YEAR", pair))
        if window == "YEAR" or annual is None:
            continue
        indexes = {when: i for i, when in enumerate(annual.dates)}
        lo, hi = indexes[trace.dates[0]], indexes[trace.dates[-1]]
        need(annual.dates[lo:hi + 1] == trace.dates, f"{year}/{window}/{pair}", "Локальные даты вне YEAR")
        row = dict(year=year, window=window, pair=pair, start=trace.dates[0], end=trace.dates[-1],
                   capital_sign_changed_days=sum(sign(annual.capital_gap[j]) != sign(trace.capital_gap[i])
                                                 for i, j in enumerate(range(lo, hi + 1))),
                   annual_left_behind_in_window=sum(v < 0 for v in annual.capital_gap[lo:hi + 1]),
                   annual_right_behind_in_window=sum(v > 0 for v in annual.capital_gap[lo:hi + 1]),
                   local_left_behind_days=sum(v < 0 for v in trace.capital_gap),
                   local_right_behind_days=sum(v > 0 for v in trace.capital_gap))
        for side in ("left", "right"):
            old, new = getattr(annual, side), getattr(trace, side)
            reset = tuple(old.drawdowns[j] - new.drawdowns[i] for i, j in enumerate(range(lo, hi + 1)))
            need(all(amount >= 0 for amount in reset), f"{year}/{window}/{pair}/{side}",
                 "Локальная просадка превышает годовую на той же дате")
            peak_i = pick_extreme(reset, True)
            row.update({f"{side}_reset_days": sum(amount > 0 for amount in reset),
                        f"{side}_max_reset_q": reset[peak_i],
                        f"{side}_reset_date": trace.dates[peak_i] if reset[peak_i] > 0 else None,
                        f"{side}_year_peak_on_reset": annual.dates[old.peaks[lo + peak_i]] if reset[peak_i] > 0 else None,
                        f"{side}_local_peak_on_reset": trace.dates[new.peaks[peak_i]] if reset[peak_i] > 0 else None,
                        f"{side}_annual_dd_on_reset_q": old.drawdowns[lo + peak_i] if reset[peak_i] > 0 else None,
                        f"{side}_local_dd_on_reset_q": new.drawdowns[peak_i] if reset[peak_i] > 0 else None})
        table.append(row)
        for item in annual.lags:
            first, last = max(lo, item.first), min(hi, item.last)
            exit_later = item.parity_or_lead is not None and item.parity_or_lead > hi
            if first > last or (first == item.first and last == item.last and not exit_later):
                continue
            cuts.append(dict(year=year, window=window, pair=pair, lagging_model=pair.split("-")[0 if item.side == "LEFT" else 1],
                             annual_start=annual.dates[item.first], annual_end=annual.dates[item.last],
                             annual_days=item.days, intersect_start=annual.dates[first],
                             intersect_end=annual.dates[last], intersect_days=last - first + 1,
                             cut_left_days=first - item.first, cut_right_days=item.last - last,
                             year_exit_date=at(annual.dates, item.parity_or_lead),
                             exit_outside_window=int(exit_later)))
    return table, cuts


def winner_rows(books, pairs):
    for year in YEARS:
        available = {model: books[year, "YEAR", model] for model in MODELS}
        if any(isinstance(book, Issue) for book in available.values()):
            yield dict(year=year, winner=None, alternative=None, status="UNKNOWN",
                       reason="Не все три полных YEAR подтверждены")
            continue
        gains = {model: book.levels[-1] for model, book in available.items()}
        best = max(gains.values())
        for model in MODELS:
            if gains[model] != best:
                continue
            for other in MODELS:
                if model == other:
                    continue
                left, right = next((a, b) for a, b in PAIRS if {a, b} == {model, other})
                pair = pair_label(left, right)
                data = pairs.get((year, "YEAR", pair))
                if data is None:
                    yield dict(year=year, winner=model, alternative=other, status="STOP",
                               reason="Годовые шкалы пары расходятся")
                    continue
                side = "LEFT" if model == left else "RIGHT"
                episodes = [item for item in data.lags if item.side == side]
                longest = max(episodes, key=lambda item: item.days, default=None)
                worst = max(episodes, key=lambda item: abs(data.capital_gap[item.worst]), default=None)
                yield dict(year=year, winner=model, alternative=other, status="OK", reason="",
                           winner_growth_q=gains[model], alternative_growth_q=gains[other],
                           gain_advantage_q=gains[model] - gains[other],
                           behind_days=sum(item.days for item in episodes),
                           longest_behind_days=longest.days if longest else 0,
                           longest_start=at(data.dates, longest.first) if longest else None,
                           longest_end=at(data.dates, longest.last) if longest else None,
                           longest_exit_date=at(data.dates, longest.parity_or_lead) if longest else None,
                           longest_strict_lead_date=at(data.dates, longest.strict_lead) if longest else None,
                           max_shortfall_q=abs(data.capital_gap[worst.worst]) if worst else Fraction(0),
                           max_shortfall_date=at(data.dates, worst.worst) if worst else None,
                           max_shortfall_exit=at(data.dates, worst.parity_or_lead) if worst else None,
                           max_shortfall_strict_lead=at(data.dates, worst.strict_lead) if worst else None)


def calculate(root):
    hashes = verify_inputs(root)
    base = root / R94 / "shared"
    panel, books, pairs = build(read_table(base / "days.csv"), read_table(base / "windows.csv"))
    resets, cuts = boundary_effects(pairs)
    tables = dict(panel=panel, daily=list(daily_rows(pairs)), drawdown_episodes=list(drawdown_rows(books)),
                  lag_episodes=list(lag_rows(pairs)), boundaries=resets, lag_boundary_cuts=cuts,
                  year_winners=list(winner_rows(books, pairs)))
    return tables, books, pairs, hashes
