"""Проверки доступности на выданных проекциях R101."""

from collections import Counter, defaultdict
from datetime import datetime
from itertools import groupby

from universe import iso_day, utc_timestamp

YEARS = (25, 35, 40, 50)
LOOKBACKS = (21, 63, 253)
CONDITIONAL_CLOSE = "conditional_nominal_vendor_close"
PATH_COMPLETE = "complete_conditional_holder_path"
FIRST_SIGNAL = "1971-12"
LAST_SIGNAL = "2021-11"
TERMINAL_MONTH = "2021-12"
THRESHOLDS = {
    "16": 16,
    "200": 200,
    "400": 400,
    "95pct": None,
}


def unique(rows, *columns):
    index = {}
    for row in rows:
        key = tuple(row[column] for column in columns)
        if any(not value for value in key) or key in index:
            raise ValueError(f"пустой ключ или дубликат {columns}: {key}")
        index[key] = row
    return index


def month_index(value):
    parsed = datetime.strptime(value, "%Y-%m")
    if len(value) != 7:
        raise ValueError(f"ожидается YYYY-MM: {value!r}")
    return parsed.year * 12 + parsed.month - 1


def shift_month(value, count):
    year, month = divmod(month_index(value) + count, 12)
    return f"{year:04d}-{month + 1:02d}"


def validate_timeline(rows):
    expected = [shift_month(FIRST_SIGNAL, offset) for offset in range(600)]
    if [row["month"] for row in rows] != expected:
        raise ValueError("пропуск, дубликат или неверный порядок месяца на оси решений")
    for row in rows:
        month = row["month"]
        if row["return_month"] != shift_month(month, 1):
            raise ValueError(f"неверный следующий месяц: {month}")
        for years in YEARS:
            included = month >= f"{2021 - years}-12"
            if row[f"y{years}"] != str(int(included)):
                raise ValueError(f"неверное окно {years}: {month}")
    return rows


def overlap_bounds(members, close, bars):
    """Точные целые интервалы при общем составе и при неизвестном пересечении составов."""
    if any(type(value) is not int or value < 0 for value in (members, close, bars)):
        raise ValueError("размеры множеств должны быть целыми неотрицательными")
    if members == 0 or max(close, bars) > members:
        raise ValueError("счетчики несовместимы с общим положительным знаменателем")
    low = max(0, close + bars - members)
    high = min(close, bars)
    return {
        "intersection_lo": low, "intersection_hi": high,
        "union_lo": close + bars - high, "union_hi": close + bars - low,
        "close_only_lo": close - high, "close_only_hi": close - low,
        "bars_only_lo": bars - high, "bars_only_hi": bars - low,
        "unlinked_intersection_lo": 0, "unlinked_intersection_hi": high,
        "unlinked_union_lo": max(close, bars), "unlinked_union_hi": close + bars,
        "unlinked_close_only_lo": close - high, "unlinked_close_only_hi": close,
    }


def threshold_status(lo, hi, target):
    if lo >= target:
        return "GUARANTEED"
    if hi >= target:
        return "POSSIBLE"
    return "BELOW"


def early_analysis(rows):
    unique(rows, "date")
    expected = [shift_month("1990-01", offset) for offset in range(120)]
    rows = sorted(rows, key=lambda row: row["date"])
    if [row["date"][:7] for row in rows] != expected:
        raise ValueError("ранняя проекция должна покрывать 120 месяцев 1990-1999")
    bounds = []
    for row in rows:
        iso_day(row["date"])
        month = row["date"][:7]
        size = int(row["members"])
        closes = [int(row[f"close{length}"]) for length in LOOKBACKS]
        candles = [int(row[f"bars{length}"]) for length in LOOKBACKS]
        if closes != sorted(closes, reverse=True) or candles != sorted(candles, reverse=True):
            raise ValueError(f"размер маски растет с окном: {month}")
        for length, close, bars in zip(LOOKBACKS, closes, candles, strict=True):
            record = {
                "month": month, "date": row["date"], "in_y25": int(month >= "1996-12"),
                "sessions": length, "archive_members": size, "closes": close, "bars": bars,
                "threshold_95_of_archive": (95 * size + 99) // 100,
                "close_minus_bars": close - bars,
                **overlap_bounds(size, close, bars),
                "common_membership_status": "ASSUMED_FOR_BOUNDS",
                "actual_overlap_status": "UNKNOWN",
                "market_denominator_status": "UNKNOWN",
            }
            for name, count in THRESHOLDS.items():
                target = count if count is not None else record["threshold_95_of_archive"]
                for field in ("closes", "bars", "intersection", "union", "unlinked_intersection",
                              "unlinked_union"):
                    lo, hi = ((record[field],) * 2 if field in ("closes", "bars")
                              else (record[f"{field}_lo"], record[f"{field}_hi"]))
                    record[f"{field}_threshold_{name}"] = (
                        "UNKNOWN" if name == "95pct" and field.startswith("unlinked")
                        else threshold_status(lo, hi, target)
                    )
            bounds.append(record)
    return bounds


def signal_groups(signals, cohorts):
    """Предсигнальный срез S03. Путь S04 на вход этой функции не подается."""
    index = unique(signals, "signal_date", "security_id")
    releases = unique(cohorts, "signal_date")
    grouped = defaultdict(list)
    for (day, _), row in index.items():
        iso_day(day)
        if (day,) not in releases:
            raise ValueError(f"нет раскрытия для ключа S03 от {day}")
        for flag in ("price7", "price2", "bars2", "cfo"):
            if row[flag] not in ("0", "1"):
                raise ValueError(f"неверный флаг S03 {day}: {flag}")
        grouped[day].append(row)
    for (day,), release in releases.items():
        iso_day(day)
        if utc_timestamp(release["signal_at_utc"]).date() != iso_day(day):
            raise ValueError(f"дата отсечки раскрытия отличается от даты сигнала: {day}")
        expected, gross, quarantined = (
            int(release[field]) for field in
            ("expected_cohort_positions", "original_admitted", "quarantined_admissions")
        )
        if not (0 <= quarantined <= gross <= expected) or expected == 0:
            raise ValueError(f"несогласованный знаменатель раскрытия: {day}")
        if len(grouped[day]) != gross - quarantined:
            raise ValueError(f"число ключей S03 не совпадает с чистым ядром: {day}")
    return index, grouped


def audit_paths(signal_index, paths):
    """Диагностика по фиксированным ключам S03 после сигнала."""
    updates = unique(paths, "signal_date", "security_id")
    foreign = updates.keys() - signal_index.keys()
    if foreign:
        raise ValueError(f"посторонний ключ S04: {min(foreign)}")
    output = []
    for day, issue in sorted(signal_index):
        path = updates.get((day, issue))
        item = {
            "signal_date": day,
            "security_id": issue,
            "in_decision_axis": int(day[:7] <= LAST_SIGNAL),
            "s04_present": int(path is not None),
        }
        reasons = []
        if path is None:
            reasons.append("S04_ABSENT")
        else:
            if path["label_quarantine"] not in ("0", "1"):
                raise ValueError(f"неверный флаг карантина {day}, {issue}")
            if not path["entry"]:
                reasons.append("FIRST_SESSION_UNAVAILABLE")
            elif iso_day(path["entry"]) <= iso_day(day):
                raise ValueError(f"вход не следует за сигналом {day}, {issue}")
            if path["end"] and (not path["entry"] or iso_day(path["end"]) <= iso_day(path["entry"])):
                raise ValueError(f"несогласованный конец пути {day}, {issue}")
            if path["quote_status"] == CONDITIONAL_CLOSE and not path["entry"]:
                raise ValueError(f"условное закрытие без даты следующей сессии {day}, {issue}")
            if path["quote_status"] != CONDITIONAL_CLOSE:
                reasons.append(path["quote_status"].upper() or "FIRST_SESSION_QUOTE_UNKNOWN")
            event = path["entry_event_status"]
            if not event or event.startswith("unresolved_"):
                reasons.append(event.upper() or "FIRST_SESSION_EVENT_UNKNOWN")
            if not path["path_status"]:
                reasons.append("HOLDER_PATH_UNKNOWN")
            elif path["path_status"] != PATH_COMPLETE:
                reasons.append(path["path_status"].upper())
            if path["label_quarantine"] == "1":
                reasons.append("LABEL_QUARANTINE")
        for field in ("entry", "end", "quote_status", "entry_event_status", "path_status",
                      "unpriced_days", "blocked_events", "label_quarantine"):
            item[field] = path[field] if path is not None and path[field] != "" else None
        item["following_close_observed"] = int(item["quote_status"] == CONDITIONAL_CLOSE)
        item["actual_execution_status"] = "UNKNOWN"
        item["obstacles"] = "|".join([*reasons, "ACTUAL_EXECUTION_UNOBSERVED"])
        output.append(item)
    return output


def dated_analysis(grouped, releases, key_audit):
    key_groups = defaultdict(list)
    for row in key_audit:
        key_groups[row["signal_date"]].append(row)

    monthly = {}
    for release in releases:
        day = release["signal_date"]
        month = day[:7]
        if month in monthly:
            raise ValueError(f"несколько срезов раскрытия за {month}")
        signals = grouped[day]
        keys = key_groups[day]
        quotes = [row for row in keys if row["following_close_observed"]]
        paths = [row for row in keys if row["s04_present"]]
        unresolved = [
            row for row in paths
            if (row["entry_event_status"] or "").startswith("unresolved_")
        ]
        counts = Counter(row["entry_event_status"] for row in paths)
        cohort_size = int(release["expected_cohort_positions"])
        signal_rows = len(signals)
        monthly[month] = {
            "signal_date": day,
            "signal_at_utc": release["signal_at_utc"],
            "cohort": release["membership_cohort"],
            "cohort_positions": cohort_size,
            "original_admitted": int(release["original_admitted"]),
            "quarantined_admissions": int(release["quarantined_admissions"]),
            "additional_round2": int(release["additional_analytical_round2"]),
            "additional_round3": int(release["additional_analytical_round3"]),
            "signal_rows": signal_rows,
            "cohort_s03_fraction": f"{signal_rows}/{cohort_size}",
            "price7": sum(row["price7"] == "1" for row in signals),
            "market4": sum(row["price2"] == row["bars2"] == "1" for row in signals),
            "full5": sum(row["price2"] == row["bars2"] == row["cfo"] == "1" for row in signals),
            "observed_s04_keys": len(paths),
            "missing_s04_keys": signal_rows - len(paths),
            "conditional_quotes": len(quotes),
            "cohort_conditional_quote_fraction": f"{len(quotes)}/{cohort_size}" if paths else None,
            "entry_event_no_record": counts["no_recorded_event"] if paths else None,
            "entry_event_cash_supported": counts["cash_amount_and_payable_supported"] if paths else None,
            "entry_event_split_document": counts["quantity_split_with_document"] if paths else None,
            "entry_event_unresolved": len(unresolved) if paths else None,
            "entry_event_unknown": counts[None] if paths else None,
            "quote_with_unresolved_entry_event": sum(row["following_close_observed"] for row in unresolved),
            "quote_with_quarantine": sum(row["label_quarantine"] == "1" for row in quotes),
            "dropped_by_following_close_filter": signal_rows - len(quotes),
            "s04_without_conditional_quote": len(paths) - len(quotes),
            "unknown_actual_executions": signal_rows,
        }
    return monthly


def longest_month_span(months):
    ordered = sorted(set(months), key=month_index)
    runs = [
        [part[1] for part in group]
        for _, group in groupby(enumerate(ordered), key=lambda part: month_index(part[1]) - part[0])
    ]
    if not runs:
        return {"months": 0, "first": None, "last": None}
    best = max(runs, key=len)
    return {"months": len(best), "first": best[0], "last": best[-1]}


def complete_calendar_years(months):
    counts = Counter(month[:4] for month in set(months))
    return sorted(int(year) for year, count in counts.items() if count == 12)


def dated_thresholds(rows):
    thresholds = {}
    for label, count in THRESHOLDS.items():
        before = 0
        after = 0
        for row in rows:
            target = count if count is not None else (95 * row["cohort_positions"] + 99) // 100
            before += row["signal_rows"] >= target
            after += row["conditional_quotes"] >= target
        thresholds[label] = {"s03_before": before, "after_future_filter": after}
    return thresholds
