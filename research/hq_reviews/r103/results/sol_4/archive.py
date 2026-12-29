"""Диагностика фиксированной архивной проекции, без торговых операций."""

from collections import Counter, defaultdict, deque
from datetime import date
from itertools import groupby
from typing import NamedTuple

FIRST_SHARED = "1996-12"
FIRST_SHARED_H60 = "2001-02"
TERMINAL = "2021-12"
RANK_FIELDS = ("mom21_group", "mom252_group", "vol63_group")
VARIANTS = ("base", "bars", "one_source", "both")
YEARS = (25, 35, 40, 50)


class Feature(NamedTuple):
    spell: str
    price_signature: tuple[int, int, int, int, int]
    ranks: tuple[int | None, int | None, int | None]

    def masks(self):
        _, adj, bars, sources, conflict = self.price_signature
        p = adj == 253 and conflict == 0
        return p, p and bars == 253, p and sources == 1, p and bars == 253 and sources == 1


class Outcome(NamedTuple):
    close_next: int | None
    close_end: int | None
    adj_end: int | None
    same_source_end: int | None
    member_end: int | None


def number(value):
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP некорректный счетчик {value!r}")
    return int(value)


def optional_number(value):
    return number(value) if value != "" else None


def month_number(value):
    day = date.fromisoformat(value + "-01")
    return day.year * 12 + day.month - 1


def shift_month(value, count):
    year, month = divmod(month_number(value) + count, 12)
    return f"{year:04d}-{month + 1:02d}"


def dated_calendar(rows):
    months = {}
    previous = None
    for row in rows:
        day = row["signal"]
        month = day[:7]
        if date.fromisoformat(day).isoformat() != day or (
            previous is not None and shift_month(previous, 1) != month
        ):
            raise ValueError(f"STOP неверная месячная ось {day}")
        previous = month
        months[month] = row
    return months


def signal_features(rows, calendar):
    """Проверить только поля на сигнале и собрать технические ключи."""
    dates = {row["signal"]: optional_number(row["intervals"]) for row in calendar.values()}
    signals = {day: {} for day, size in dates.items() if size is not None}
    for row in rows:
        day, series, spell = row["signal"], row["series"], row["spell"]
        if day not in signals or not series or not spell or series in signals[day]:
            raise ValueError(f"STOP неверный или повторный ключ {day}, {series}")
        close, adj, bars, sources, conflict = (number(row[field]) for field in (
            "history_close", "history_adj", "history_bars", "sources253", "conflict"
        ))
        if not (0 <= adj <= close <= 253 and 0 <= bars <= close
                and 0 <= sources <= 253 and conflict in (0, 1)) or (close > 0 and not sources):
            raise ValueError(f"STOP несогласованные ценовые маски {day}, {series}")
        r1, r2, r3 = (optional_number(row[field]) for field in RANK_FIELDS)
        if any(value is not None and value not in range(1, 6) for value in (r1, r2, r3)):
            raise ValueError(f"STOP группа вне диапазона {day}, {series}")
        signals[day][series] = Feature(spell, (close, adj, bars, sources, conflict), (r1, r2, r3))
    for day, items in signals.items():
        if len(items) != dates[day]:
            raise ValueError(f"STOP неполный или лишний набор на сигнале {day}")
    return signals


def observed_after(rows, calendar, signals):
    """Прикрепить статусы только по полному ключу после фиксации текущего набора."""
    output = defaultdict(dict)
    dates = {}
    for row in rows:
        day, series = row["signal"], row["series"]
        if day[:7] >= TERMINAL or series not in signals.get(day, ()) or series in output[day]:
            raise ValueError(f"STOP чужой или повторный ключ после сигнала {day}, {series}")
        pair = row["next_session"], row["month_end"]
        if day not in dates:
            later_month = shift_month(day[:7], 1)
            if (pair[0][:7] != later_month or pair[1] != calendar[later_month]["signal"]
                    or not date.fromisoformat(day) < date.fromisoformat(pair[0]) <= date.fromisoformat(pair[1])):
                raise ValueError(f"STOP неверные даты исхода {day}")
            dates[day] = pair
        if dates[day] != pair:
            raise ValueError(f"STOP разные границы исхода на дате {day}")
        values = Outcome(*(optional_number(row[field]) for field in Outcome._fields))
        if any(flag not in (0, 1, None) for flag in values):
            raise ValueError(f"STOP неверный флаг после сигнала {day}, {series}")
        output[day][series] = values
    return output, dates


def history_pools(calendar, signals, after, end_dates):
    """Непрерывные 60 опорных месяцев. Исход t-1 и будущие исходы недоступны на t."""
    recent = deque(maxlen=2)
    result = {}
    days = [row["signal"] for row in calendar.values()]
    previous_streak = {}
    for index, day in enumerate(days):
        current = signals.get(day)
        sufficient = index >= 61 and all(key in signals for key in days[index - 61:index - 1])
        if current is None or not sufficient:
            result[day] = None
        else:
            pools = {variant: set() for variant in VARIANTS}
            old_day, historical = recent[0]
            if old_day in end_dates and end_dates[old_day][1] >= day:
                raise ValueError(f"STOP прежний исход еще недоступен на {day}")
            for series, feature in current.items():
                lengths = historical.get((series, feature.spell))
                if lengths is not None:
                    for mask, length, variant in zip(feature.masks(), lengths, VARIANTS, strict=True):
                        if mask and length >= 60:
                            pools[variant].add(series)
            result[day] = pools
        streak = {}
        for series, past_outcome in after.get(day, {}).items():
            if past_outcome.adj_end != 1 or past_outcome.member_end != 1:
                continue
            feature = signals[day][series]
            key = series, feature.spell
            lengths = previous_streak.get(key, (0, 0, 0, 0))
            base, bars, source, both = feature.masks()
            unchanged = past_outcome.same_source_end == 1
            predicates = base, bars, source and unchanged, both and unchanged
            streak[key] = tuple(
                min(length + 1, 60) if passed else 0
                for length, passed in zip(lengths, predicates, strict=True)
            )
        recent.append((day, streak))
        previous_streak = streak
    return result


def compare_signals(current, previous):
    """Сравнить буквальные обозначения при неизменных ценовых масках."""
    common = current.keys() & previous.keys()
    current_only = current.keys() - common
    previous_only = previous.keys() - common
    shared_p = set()
    changed = set()
    transitions = Counter()
    for series in common:
        new, old = current[series], previous[series]
        if new.price_signature != old.price_signature:
            raise ValueError(f"STOP ценовые маски расходятся у общего обозначения {series}")
        if new.masks()[0]:
            shared_p.add(series)
            if any(value is None for value in (*old.ranks, *new.ranks)):
                raise ValueError(f"STOP отсутствует группа у общего P {series}")
            if new.ranks != old.ranks:
                changed.add(series)
            for field, a, b in zip(RANK_FIELDS, old.ranks, new.ranks, strict=True):
                transitions[field, a, b] += 1
    return {
        "labels_both": len(common),
        "only_103": len(current_only), "only_102": len(previous_only),
        "p_both": len(shared_p),
        "p_only_103": {series for series in current_only if current[series].masks()[0]},
        "p_only_102": {series for series in previous_only if previous[series].masks()[0]},
        "shared_p_rank_changed": changed,
        "transitions": transitions,
    }


def count_after(pool, observed, field):
    statuses = Counter(getattr(observed[series], field) if series in observed else None for series in pool)
    return (statuses[0] if not statuses[None] else None), statuses[None]


def support_count(pools, field):
    return None if pools is None else len(pools[field])


def calendar_axis(coverage, calendar):
    expected = [shift_month("1971-12", offset) for offset in range(600)]
    if [row["signal"][:7] for row in coverage] != expected:
        raise ValueError("STOP неполная 600-месячная ось")
    for row in coverage:
        month = row["signal"][:7]
        if (row["signal"] != calendar[month]["signal"]
                or row["return_month"] != shift_month(month, 1)
                or row["full_mask"] != calendar[shift_month(month, -61)]["mask1990"]):
            raise ValueError(f"STOP общий календарь расходится на {row['signal']}")


def shape_month(source, known, pools, outcome, compared):
    p_sets = {variant: set() for variant in VARIANTS}
    if known is not None:
        for series, feature in known.items():
            for variant, passes in zip(VARIANTS, feature.masks(), strict=True):
                if passes:
                    p_sets[variant].add(series)
    raw = None if known is None else len(known)
    p = None if known is None else len(p_sets["base"])
    h60 = support_count(pools, "base")
    for field, measured in (("rows", raw), ("p", p), ("h60", h60)):
        if optional_number(source[field]) != measured:
            raise ValueError(f"STOP общий контроль {field} расходится на {source['signal']}: {measured}")
    if known is None:
        next_missing = end_missing = next_unknown = end_unknown = None
    else:
        next_missing, next_unknown = count_after(p_sets["base"], outcome, "close_next")
        end_missing, end_unknown = count_after(p_sets["base"], outcome, "close_end")
    row = {
        **{field: source[field] for field in ("signal", "return_month", "rows", "p", "h60")},
        "p_missing_next": next_missing, "p_missing_end": end_missing,
        "p_only_103": len(compared["p_only_103"]) if compared is not None else None,
        "p_only_102": len(compared["p_only_102"]) if compared is not None else None,
        "shared_p_rank_changed": len(compared["shared_p_rank_changed"]) if compared is not None else None,
        "p_next_unknown": next_unknown, "p_end_unknown": end_unknown,
        "full_mask": source["full_mask"],
        "p_full_bars": len(p_sets["bars"]) if known is not None else None,
        "p_one_source": len(p_sets["one_source"]) if known is not None else None,
        "p_full_bars_one_source": len(p_sets["both"]) if known is not None else None,
        "h60_full_bars": support_count(pools, "bars"),
        "h60_one_source": support_count(pools, "one_source"),
        "h60_full_bars_one_source": support_count(pools, "both"),
        "historical_issue_identity": "UNKNOWN",
        "actual_execution_status": "UNKNOWN",
    }
    return row, p_sets["base"]


def archive_comparison(source, compared, current_h60, previous_h60, previous_control):
    day = source["signal"]
    p_103_only, p_102_only, shared = compared["p_only_103"], compared["p_only_102"], compared["p_both"]
    for field, measured in (
        ("labels_both", compared["labels_both"]),
        ("r102_rows", compared["labels_both"] + compared["only_102"]),
        ("rows", compared["labels_both"] + compared["only_103"]),
        ("p_both", shared),
        ("p", shared + len(p_103_only)),
        ("r102_p", shared + len(p_102_only)),
    ):
        if optional_number(source[field]) != measured:
            raise ValueError(f"STOP общий контроль пересечения {field} расходится на {day}")
    before = after = both = only_before = only_after = None
    if day[:7] >= FIRST_SHARED_H60:
        if current_h60 is None or previous_h60 is None:
            raise ValueError(f"STOP нет общей полной истории {day}")
        new, old = current_h60["base"], previous_h60["base"]
        before, after = len(old), len(new)
        if before != optional_number(source["r102_h60"]) or before != number(previous_control[day]["h60"]):
            raise ValueError(f"STOP контроль H60 R102 расходится на {day}: {before}")
        both, only_before, only_after = len(new & old), len(old - new), len(new - old)
    return {
        "signal": day,
        "period": "EARLY_37" if day[:7] <= "1999-12" else "LATER_263",
        "rows_102": source["r102_rows"], "rows_103": source["rows"],
        "labels_both": compared["labels_both"],
        "labels_only_102": compared["only_102"], "labels_only_103": compared["only_103"],
        "p_102": source["r102_p"], "p_103": source["p"],
        "p_both": shared, "p_only_102": len(p_102_only), "p_only_103": len(p_103_only),
        "shared_p_rank_changed": len(compared["shared_p_rank_changed"]),
        **{f"{feature}_changed": sum(
            count for (field, a, b), count in compared["transitions"].items() if field == feature and a != b
        ) for feature in RANK_FIELDS},
        "h60_102": before, "h60_103": after, "h60_both": both,
        "h60_only_102": only_before, "h60_only_103": only_after,
        "h60_comparison_status": "CONDITIONAL" if before is not None else "UNKNOWN",
    }


def time_history(rows):
    intervals = [
        [part[1] for part in run]
        for _, run in groupby(enumerate(rows), lambda part: month_number(part[1]["return_month"]) - part[0])
    ]
    longest = max(intervals, key=len, default=[])
    years = Counter(row["return_month"][:4] for row in rows)
    return len(longest), sum(count == 12 for count in years.values())


def window_sensitivity(months):
    outputs = []
    for years in YEARS:
        window = months[-12 * years:]
        for name, p_field, h_field in (
            ("BASE", "p", "h60"), ("FULL_BARS", "p_full_bars", "h60_full_bars"),
            ("ONE_SOURCE", "p_one_source", "h60_one_source"),
            ("BOTH", "p_full_bars_one_source", "h60_full_bars_one_source"),
        ):
            h_known = [row for row in window if row[h_field] not in ("", None)]
            h_ready = [row for row in h_known if int(row[h_field]) >= 16]
            longest, full_years = time_history(h_ready)
            mask_longest, mask_years = time_history([row for row in h_ready if row["full_mask"] == "1"])
            outputs.append({
                "years": years, "required_signals": len(window), "variant": name,
                "first_signal": window[0]["signal"], "last_signal": window[-1]["signal"],
                "raw_archive_months": sum(row["rows"] not in ("", None) for row in window),
                "p_rows": sum(int(row[p_field]) for row in window if row[p_field] not in ("", None)),
                "h60_known_months": len(h_known), "h60_unknown_months": len(window) - len(h_known),
                "h60_rows": sum(int(row[h_field]) for row in h_known), "h60_ge16_months": len(h_ready),
                "first_h60_ge16_signal": h_ready[0]["signal"] if h_ready else None,
                "longest_h60_ge16_months": longest, "full_return_years_h60_ge16": full_years,
                "h60_ge16_months_full_mask": sum(row["full_mask"] == "1" for row in h_ready),
                "longest_h60_ge16_months_full_mask": mask_longest,
                "full_return_years_h60_ge16_full_mask": mask_years,
                "wide_market_account_years": 0, "wide_market_status": "UNKNOWN", "market_run": "STOP",
            })
    return outputs
