"""Ширина состава, календарный охват и потери по площадкам на входах R114."""

import csv
from collections import Counter, defaultdict
from fractions import Fraction


ORIGIN = "1972-01"
END = "2021-12"
YEARS = (25, 35, 40, 50)
THRESHOLDS = (8, 16, 500)
HISTORY_LENGTHS = {"p9": 9, "p60": 60, "p72": 72, "q9": 9, "q60": 60, "q72": 72}
COMPARISONS = (
    ("all", "q60"), ("all", "p60"), ("q60", "p60"), ("p60", "p72"),
    ("q60", "q72"), ("all", "q72"), ("all", "p72"), ("q72", "p72"),
)


def _csv(path, fields):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames != fields.split(","):
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"STOP: нарушена форма строки {reader.line_num} в {path.name}")
            yield row


def _counts(row, age):
    from api import FIELDS, count

    counts = {"full": count(row["full"])}
    for field, months in HISTORY_LENGTHS.items():
        present = row[field] != ""
        if present and age < months:
            raise ValueError(f'STOP: история {field} раньше начала, {row["month"]}/{row["venue"]}')
        if not present and age >= months:
            raise ValueError(f'UNKNOWN: пропуск {field} после начала, {row["month"]}/{row["venue"]}')
        counts[field] = count(row[field]) if present else None
    for mode in ("p", "q"):
        nested = [counts[field] for field in ("full", mode + "9", mode + "60", mode + "72") if counts[field] is not None]
        if any(a < b for a, b in zip(nested, nested[1:])):
            raise ValueError(f'STOP: история не вложена по длине, {row["month"]}/{row["venue"]}')
    for months in (9, 60, 72):
        p, q = (counts[mode + str(months)] for mode in ("p", "q"))
        if p is not None and p > q:
            raise ValueError(f'STOP: строгий состав шире расширенного, {row["month"]}/{row["venue"]}')
    return {group: counts[field] for group, field in FIELDS.items()}


def read_history(path):
    """Принять опубликованный календарь или его префикс."""
    from api import FIELDS, VENUES, month_index, venue_rows, width

    grouped = defaultdict(list)
    for row in _csv(path, "month,signal,venue,full,p9,p60,p72,q9,q60,q72"):
        month_index(row["month"])
        grouped[row["month"]].append(row)

    history = []
    for age, (month, rows) in enumerate(sorted(grouped.items())):
        if month > END:
            raise ValueError("STOP: месяц вне опубликованного периода")
        if month_index(month) != month_index(ORIGIN) + age:
            raise ValueError(f"UNKNOWN: нарушена месячная сетка до {month}")
        mapped = venue_rows(rows)
        by_venue = {"ALL": {group: width(rows, group) for group in FIELDS}}
        by_venue.update((str(venue), _counts(mapped[venue], age)) for venue in VENUES)
        history.append(dict(month=month, signal=rows[0]["signal"], counts=by_venue))
    return history


def read_control(path):
    from api import FIELDS, count

    control = {}
    for row in _csv(path, "years,group,available,first,distinct,observations,minimum"):
        index = count(row["years"]), row["group"]
        if index[0] not in YEARS or index[1] not in FIELDS or index in control:
            raise ValueError(f"STOP: неверный или повторный контроль окна {index}")
        control[index] = {
            "first": row["first"],
            **{field: count(row[field]) for field in ("available", "distinct", "observations", "minimum")},
        }
    if control.keys() != {(years, group) for years in YEARS for group in FIELDS}:
        raise ValueError("UNKNOWN: неполный контроль окон")
    return control


def _widths(rows):
    table = []
    for entry in rows:
        for venue, counts in entry["counts"].items():
            unknown = [group for group, n in counts.items() if n is None]
            row = dict(month=entry["month"], signal=entry["signal"], venue=venue, **counts)
            for base, kept in COMPARISONS:
                a, b = counts[base], counts[kept]
                row[f"loss_{base}_{kept}"] = None if a is None or b is None else a - b
            row.update(
                status="UNKNOWN" if unknown else "OK",
                unknown_groups=",".join(unknown), reason="CALENDAR_WARMUP" if unknown else "",
            )
            table.append(row)
    return table


def _series(rows, group):
    return [(row["month"], row["signal"], row["counts"]["ALL"][group]) for row in rows]


def _window(series, years, group, control):
    known = [(month, signal, n) for month, signal, n in series if n is not None]
    minimum = min((n for _, _, n in known), default=None)
    minima = [(month, signal) for month, signal, n in known if n == minimum]
    first, first_signal, _ = known[0] if known else (None, None, None)
    observations = sum(n for _, _, n in known)
    computed = dict(available=len(known), first=first, observations=observations, minimum=minimum)
    if any(control[field] != value for field, value in computed.items()):
        raise ValueError(f"STOP: расходится контроль окна {years}/{group}")
    distinct = control["distinct"]
    if not minimum <= distinct <= observations:
        raise ValueError(f"STOP: невозможное суммарное число выпусков {years}/{group}")
    return dict(
        years=years, group=group, requested=len(series), **computed, first_signal=first_signal,
        unknown_months=len(series) - len(known), distinct_hq=distinct,
        minimum_months=tuple(month for month, _ in minima), minimum_signals=tuple(signal for _, signal in minima),
        status="OK" if len(known) == len(series) else "UNKNOWN",
        reason="CALENDAR_WARMUP" if len(known) != len(series) else "",
    )


def _full_year_streak(qualified):
    counts = Counter(int(month[:4]) for month in qualified)
    complete = sorted(year for year, n in counts.items() if n == 12)
    first = last = start = previous = None
    longest = 0
    for year in complete:
        if previous is None or year != previous + 1:
            start = year
        length = year - start + 1
        if length > longest:
            first, last, longest = start, year, length
        previous = year
    return first, last, longest


def threshold_row(series, years, group, threshold):
    unknown, below, qualified = [], [], []
    for item in series:
        n = item[2]
        if n is None:
            unknown.append(item)
        elif n < threshold:
            below.append(item)
        else:
            qualified.append(item)
    missing = unknown[0] if unknown else (None, None, None)
    shortage = below[0] if below else (None, None, None)
    certified = qualified[0] if qualified else (None, None, None)
    first_year, last_year, full_years = _full_year_streak(month for month, _, _ in qualified)
    return dict(
        years=years, group=group, threshold=threshold, qualified_months=len(qualified),
        unknown_months=len(unknown), below_months=len(below),
        first_unknown_month=missing[0], first_unknown_signal=missing[1],
        first_below_month=shortage[0], first_below_signal=shortage[1], first_below_width=shortage[2],
        first_qualified_month=certified[0], first_qualified_signal=certified[1],
        first_full_year=first_year, last_full_year=last_year, continuous_full_years=full_years,
        status="BELOW" if below else "UNKNOWN" if unknown else "OK",
        reason="KNOWN_SHORTAGE" if below else "CALENDAR_WARMUP" if unknown else "",
    )


def _common_series(rows):
    out = []
    for row in rows:
        counts = row["counts"]["ALL"].values()
        common = None if None in counts else min(counts)
        out.append((row["month"], row["signal"], common))
    return out


def loss_row(rows, years, venue, base, kept):
    pairs = [(r["counts"][venue][base], r["counts"][venue][kept]) for r in rows]
    comparable = [(a, b) for a, b in pairs if a is not None and b is not None]
    outside = [a for a, b in pairs if a is not None and b is None]
    base_pairs = sum(a for a, _ in comparable) if comparable else None
    kept_pairs = sum(b for _, b in comparable) if comparable else None
    lost = base_pairs - kept_pairs if comparable else None
    return dict(
        years=years, venue=venue, base=base, kept=kept,
        matched_months=len(comparable), calendar_missing_months=len(rows) - len(comparable),
        calendar_known_base_months=len(outside), calendar_base_pairs=sum(outside),
        base_pairs=base_pairs, kept_pairs=kept_pairs, lost_pairs=lost,
        loss_share=Fraction(lost, base_pairs) if base_pairs else None,
        status="UNKNOWN" if len(comparable) != len(rows) else "OK",
        reason="CALENDAR_WARMUP" if len(comparable) != len(rows) else "",
        undefined_share="NO_BASE_PAIRS" if not base_pairs else "",
    )


def analyze(history, control):
    from api import FIELDS, VENUES

    if len(history) != 600 or history[-1]["month"] != END:
        raise ValueError("UNKNOWN: для полной сводки нужны 600 месяцев")
    windows, thresholds, losses = [], [], []
    for years in YEARS:
        rows = history[-years * 12:]
        for group in FIELDS:
            series = _series(rows, group)
            windows.append(_window(series, years, group, control[years, group]))
            thresholds.extend(threshold_row(series, years, group, n) for n in THRESHOLDS)
        common = _common_series(rows)
        thresholds.extend(threshold_row(common, years, "common", n) for n in THRESHOLDS)
        for base, kept in COMPARISONS:
            for venue in ("ALL", *map(str, VENUES)):
                losses.append(loss_row(rows, years, venue, base, kept))
    summary = dict(
        first_month=history[0]["month"], last_month=history[-1]["month"], months=len(history),
        windows=windows, thresholds=thresholds, venue_losses=losses,
        first_main_window=history[-300], last_main_window=history[-1],
    )
    return (_widths(history), windows, thresholds, losses), summary
