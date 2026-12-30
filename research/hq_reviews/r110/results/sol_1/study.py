"""Применение точных границ к опубликованным помесячным численностям."""

import csv
import json
from collections import Counter
from datetime import date

from persistence import age_histories, spans


HORIZONS = (12, 36, 60)
WINDOWS = (25, 35, 40, 50)
WIDTHS = (8, 500, 2000)
TOTAL = 600


def _number(value, name):
    if value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"STOP: {name} не является численностью") from error


def read_series(path):
    fs, ks, dates = [], [], []
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if not {"t", "signal", "status", "f", "k"} <= set(reader.fieldnames or ()):
            raise ValueError("STOP: в series.csv отсутствуют обязательные поля")
        for t, row in enumerate(reader):
            if _number(row["t"], "t") != t or t >= TOTAL:
                raise ValueError("STOP: неверная ось сигналов series.csv")
            try:
                signal = date.fromisoformat(row["signal"])
            except (TypeError, ValueError) as error:
                raise ValueError(f"STOP: неверная дата сигнала t={t}") from error
            year_offset, month_index = divmod(11 + t, 12)
            if (signal.year, signal.month) != (1971 + year_offset, month_index + 1):
                raise ValueError(f"STOP: календарь сигнала не совпал t={t}")
            f, k = _number(row["f"], "f"), _number(row["k"], "k")
            if row["status"] not in ("OK", "UNKNOWN") or (row["status"] == "UNKNOWN") != (f is None):
                raise ValueError(f"STOP: статус не совпал с f t={t}")
            dates.append(signal.isoformat())
            fs.append(f)
            ks.append(k)
    if len(fs) != TOTAL:
        raise ValueError("UNKNOWN: в series.csv отсутствуют сигналы календаря")
    if ks[-1] is not None:
        raise ValueError("STOP: задан переход после последней даты")
    if any(k is not None and (fs[t] is None or fs[t + 1] is None) for t, k in enumerate(ks[:-1])):
        raise ValueError("STOP: известный переход на неизмеренной дате series.csv")
    return fs, ks[:-1], dates


def classify(bound, width):
    if bound is None:
        return "UNKNOWN"
    low, high = bound
    if low >= width:
        return "GUARANTEED"
    return "POSSIBLE_ONLY" if high >= width else "EXCLUDED"


def management_month(t):
    if t is None:
        return None
    return f"{1972 + t // 12}-{1 + t % 12:02d}"


def longest(indices):
    best = (0, None, None)
    start = end = None
    for t in indices:
        if end is None or t != end + 1:
            start = t
        end = t
        if end - start + 1 > best[0]:
            best = (end - start + 1, start, end)
    return best


def _full_years(timesteps, start, stop):
    known = set(timesteps)
    first_january = start + (-start % 12)
    return [1972 + t // 12 for t in range(first_january, stop - 11, 12)
            if all(i in known for i in range(t, t + 12))]


def _periods(label, indices, start, stop):
    length, first, last = longest(indices)
    years = _full_years(indices, start, stop)
    years_in_run = 0 if not length else sum(
        first <= 12 * (y - 1972) and 12 * (y - 1972) + 11 <= last
        for y in years
    )
    return {
        label + "_longest": length, label + "_start_t": first, label + "_end_t": last,
        label + "_start_month": management_month(first), label + "_end_month": management_month(last),
        label + "_full_years": len(years), label + "_full_years_in_run": years_in_run,
        label + "_years": " ".join(map(str, years)),
    }


def coverage(bounds, start, width):
    t_range = range(start, start + len(bounds))
    stop = t_range.stop
    statuses = {t: classify(bound, width) for t, bound in zip(t_range, bounds, strict=True)}
    totals = Counter(statuses.values())
    result = dict(
        signals=len(bounds), guaranteed=totals["GUARANTEED"], possible_only=totals["POSSIBLE_ONLY"],
        excluded=totals["EXCLUDED"], unknown=totals["UNKNOWN"],
        known_full_years=len(_full_years([t for t in t_range if statuses[t] != "UNKNOWN"], start, stop)),
    )
    result.update(_periods("guaranteed", [t for t in t_range if statuses[t] == "GUARANTEED"], start, stop))
    result.update(_periods("possible", [t for t in t_range if statuses[t] in ("GUARANTEED", "POSSIBLE_ONLY")],
                           start, stop))
    return result


def build_bounds(fs, ks):
    return {h: spans(fs, ks, h) for h in (*HORIZONS, 119, 120)}


def qualification_loss(fs, ks, split, end, prior, current):
    """Точные границы числа текущих рядов без требуемой предыстории."""
    low, high = prior
    departures = sum(fs[i] - ks[i] for i in range(split, end))
    return max(0, fs[split] - high - departures), min(fs[split] - low, current[1])


def training_rows(fs, ks, bounds, offset=0):
    """Три разных множества и потеря из-за добавления прошлого обучения к текущему F."""
    out = []
    for u in range(len(fs)):
        single = bounds[60][u]
        prior = bounds[119][u - 1] if u >= 120 else None
        current = bounds[120][u]
        drop = None
        if current is not None:
            start = u - 60
            drop = qualification_loss(fs, ks, start, u, bounds[60][start], single)
        out.append(dict(u=offset + u, single=single, train_only=prior, train_current=current, drop=drop))
    return out


def _pair_fields(label, bounds):
    return {
        label + "_low": bounds[0] if bounds is not None else None,
        label + "_high": bounds[1] if bounds is not None else None,
    }


def span_rows(bounds):
    return [
        dict(t=t, h=h, low=None if interval is None else interval[0], high=None if interval is None else interval[1])
        for h in HORIZONS for t, interval in enumerate(bounds[h])
    ]


def _check_witnesses(low, high, fs, ks, bounds):
    for tag, hist, endpoint in (("LOW", low, 0), ("HIGH", high, 1)):
        for t, ages in enumerate(hist):
            if ages is None:
                continue
            if sum(ages.values()) != fs[t]:
                raise ValueError(f"STOP: не сходится f в свидетеле {tag}, t={t}")
            if t and hist[t-1] is not None and ks[t-1] is not None:
                if sum(n for age, n in ages.items() if age) != ks[t-1]:
                    raise ValueError(f"STOP: не сходится k в свидетеле {tag}, t={t}")
                if any(n > hist[t-1].get(age-1, 0) for age, n in ages.items() if age):
                    raise ValueError(f"STOP: в свидетеле {tag} выросла старая когорта, t={t}")
            for h, results in bounds.items():
                target = results[t]
                if target is not None:
                    reached = sum(n for age, n in ages.items() if age >= h)
                    if reached != target[endpoint]:
                        raise ValueError(f"STOP: граница не достигнута в свидетеле {tag}, t={t}, h={h}")


def witnesses(fs, ks, bounds):
    low, high = age_histories(fs, ks, oldest=False), age_histories(fs, ks, oldest=True)
    _check_witnesses(low, high, fs, ks, bounds)
    rows = []
    for tag, hist in (("LOW", low), ("HIGH", high)):
        for t, ages in enumerate(hist):
            rows.append(dict(
                t=t, trajectory=tag, status="OK" if ages is not None else "UNKNOWN",
                cohort_counts=json.dumps(sorted(ages.items()), separators=(",", ":")) if ages is not None else None,
            ))
    return rows


def analyze(fs, ks):
    bounds = build_bounds(fs, ks)
    train = training_rows(fs, ks, bounds)
    window_rows, training_summaries = [], []
    for years in WINDOWS:
        s = len(fs) - 12 * years
        for h in HORIZONS:
            for width in WIDTHS:
                window_rows.append(dict(years=years, h=h, width=width, **coverage(bounds[h][s:], s, width)))
        clipped = training_rows(fs[s:], ks[s:], build_bounds(fs[s:], ks[s:]), offset=s)
        for setting, rows in (("PREHISTORY", train[s:]), ("CLIPPED", clipped)):
            for kind in ("single", "train_only", "train_current"):
                training_summaries.append(dict(
                    years=years, history=setting, criterion=kind, width=8,
                    **coverage([r[kind] for r in rows], s, 8),
                ))
    train_table = [
        dict(u=r["u"], **_pair_fields("single", r["single"]), **_pair_fields("train_only", r["train_only"]),
             **_pair_fields("train_current", r["train_current"]), **_pair_fields("drop", r["drop"]))
        for r in train
    ]
    tables = dict(spans=span_rows(bounds), windows=window_rows, training=train_table,
                  training_windows=training_summaries, witnesses=witnesses(fs, ks, bounds))
    horizon_unknown = {
        h: dict(insufficient_history=min(h, len(fs)), absent_counts=sum(x is None for x in bounds[h][h:]))
        for h in HORIZONS
    }
    receipt = dict(
        signals=len(fs), transitions=len(ks), earliest_signal_windows={y: len(fs)-12*y for y in WINDOWS},
        unknown_by_horizon=horizon_unknown,
        windows=window_rows, training_windows=training_summaries,
        sample_start_25=train[len(fs)-300], sample_last=train[-1], last_feature={h: bounds[h][-1] for h in HORIZONS},
        first_train_current_guarantee=next((x["u"] for x in train if classify(x["train_current"], 8) == "GUARANTEED"), None),
    )
    return tables, receipt
