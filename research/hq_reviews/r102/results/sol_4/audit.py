"""Статическая диагностика ценовых масок и очереди связей."""

from collections import Counter, defaultdict
from datetime import date
from itertools import groupby

HORIZONS = (22, 64, 253)
COMPARABLE_HORIZONS = (21, 63, 253)
YEARS = (25, 35, 40, 50)
FIRST = "1996-12"
LAST = "2021-11"
EARLY_LAST = "1999-12"
TERMINAL = "2021-12"
MASKS = tuple(f"{name}{length}" for name in ("close", "bars") for length in HORIZONS) + ("p",)
OUTCOME_FIELDS = ("close_next", "close_end", "adj_end", "same_source_end", "member_end")


def month_number(value):
    day = date.fromisoformat(value + "-01")
    return day.year * 12 + day.month - 1


def shift_month(value, count):
    year, month = divmod(month_number(value) + count, 12)
    return f"{year:04d}-{month + 1:02d}"


def by_unique_key(rows, *fields):
    indexed = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in indexed or not all(key):
            raise ValueError(f"пустой или повторный ключ {fields}: {key}")
        indexed[key] = row
    return indexed


def count_value(value):
    if not value.isascii() or not value.isdigit():
        raise ValueError(f"ожидался неотрицательный счетчик: {value!r}")
    return int(value)


def pre_signal(series, calendar):
    """Проверить предсигнальные строки и вычислить маски без результатов после сигнала."""
    sessions = by_unique_key(calendar, "signal")
    days_by_month = {}
    for (signal,), row in sessions.items():
        if date.fromisoformat(signal).isoformat() != signal or signal[:7] in days_by_month:
            raise ValueError(f"некорректная месячная дата календаря: {signal}")
        days_by_month[signal[:7]] = signal
        if row["intervals"]:
            count_value(row["intervals"])
    index = by_unique_key(series, "signal", "series")
    grouped = defaultdict(list)
    for (signal, key), row in index.items():
        if (signal,) not in sessions or not row["spell"]:
            raise ValueError(f"строка состава без календаря или периода: {signal}, {key}")
        close, adj, bars, sources = (
            count_value(row[field]) for field in ("history_close", "history_adj", "history_bars", "sources253")
        )
        if not (0 <= adj <= close <= 253 and 0 <= bars <= close and sources <= 253):
            raise ValueError(f"несогласованные истории: {signal}, {key}")
        if (close > 0 and sources == 0) or row["conflict"] not in ("0", "1"):
            raise ValueError(f"несогласованные флаги: {signal}, {key}")
        allowed = row["conflict"] == "0"
        masks = {f"close{length}": allowed and close >= length for length in HORIZONS}
        masks.update({f"bars{length}": allowed and bars >= length for length in HORIZONS})
        masks["p"] = allowed and adj == 253
        grouped[signal].append({
            "series": key, "spell": row["spell"], "close": close, "adj": adj, "bars": bars,
            "sources253": sources, "conflict": not allowed, "masks": masks,
        })
    for (day,), row in sessions.items():
        observed = len(grouped.get(day, ()))
        if not row["intervals"]:
            if observed:
                raise ValueError(f"ключи в неописанном календарном месяце: {day}")
        elif count_value(row["intervals"]) != observed:
            raise ValueError(f"число ключей не совпадает с заявленным составом: {day}")
    return days_by_month, grouped


def audit_future(after, grouped, days_by_month):
    """Послесигнальная диагностика. Отсутствие строки остается неизвестным."""
    outcomes = by_unique_key(after, "signal", "series")
    signal_keys = {(day, row["series"]) for day, records in grouped.items() for row in records}
    foreign = outcomes.keys() - signal_keys
    if foreign:
        raise ValueError(f"посторонний ключ выходной маски: {min(foreign)}")
    expected = {}
    for (signal, series), row in outcomes.items():
        if signal[:7] >= TERMINAL:
            raise ValueError(f"у итогового месяца нет следующего решения: {signal}")
        next_session, month_end = row["next_session"], row["month_end"]
        if signal not in expected:
            assert_next_session = date.fromisoformat(next_session)
            assert_month_end = date.fromisoformat(month_end)
            next_month = shift_month(signal[:7], 1)
            if (next_session[:7] != next_month or not date.fromisoformat(signal) < assert_next_session
                    <= assert_month_end or days_by_month.get(next_month) != month_end):
                raise ValueError(f"неверная следующая сессия или граница месяца: {signal}")
            expected[signal] = next_session, month_end
        elif expected[signal] != (next_session, month_end):
            raise ValueError(f"несогласованные сроки выходных масок: {signal}, {series}")
        if any(row[field] not in ("0", "1", "") for field in OUTCOME_FIELDS):
            raise ValueError(f"неверный флаг после сигнала: {signal}, {series}")
    return outcomes


def monthly_audit(month, signal, records, outcomes):
    views = {name: [] for name in (
        "all", *MASKS, *(f"{name}_source1" for name in MASKS), "zero_signal_close",
        "short_close253", "multiple_sources253", "no_source_code253", "known_conflict",
    )}
    for row in records:
        views["all"].append(row)
        for mask, passed in row["masks"].items():
            if passed:
                views[mask].append(row)
                if row["sources253"] == 1:
                    views[f"{mask}_source1"].append(row)
        if row["conflict"]:
            views["known_conflict"].append(row)
        elif row["close"] == 0:
            views["zero_signal_close"].append(row)
        elif row["close"] < 253:
            views["short_close253"].append(row)
        if row["sources253"] > 1:
            views["multiple_sources253"].append(row)
        elif row["sources253"] == 0:
            views["no_source_code253"].append(row)

    details = []
    for name, view in views.items():
        next_counts, end_counts = Counter(), Counter()
        for row in view:
            observed = outcomes.get((signal, row["series"]), {})
            next_counts[observed.get("close_next") or "UNKNOWN"] += 1
            end_counts[observed.get("close_end") or "UNKNOWN"] += 1
        details.append({
            "month": month, "signal": signal, "mask": name, "signal_rows": len(view),
            "close_next_yes": next_counts["1"], "close_next_no": next_counts["0"],
            "close_next_unknown": next_counts["UNKNOWN"], "close_month_end_yes": end_counts["1"],
            "close_month_end_no": end_counts["0"], "close_month_end_unknown": end_counts["UNKNOWN"],
            "actual_execution_status": "UNKNOWN",
        })
    p = next(row for row in details if row["mask"] == "p")
    main = {
        "month": month, "return_month": shift_month(month, 1), "rows": len(records),
        **{name: len(views[name]) for name in MASKS if name != "p"},
        "p_count": len(views["p"]), "p_missing_next": p["close_next_no"],
        "signal": signal, "close_zero_without_conflict": len(views["zero_signal_close"]),
        "close_positive_short253_without_conflict": len(views["short_close253"]),
        "known_conflicts": len(views["known_conflict"]), "sources253_none": len(views["no_source_code253"]),
        "sources253_multiple": len(views["multiple_sources253"]),
        "p_source1": len(views["p_source1"]), "p_next_yes": p["close_next_yes"],
        "p_next_unknown": p["close_next_unknown"], "dated_issue_link_status": "UNKNOWN",
        "documented_absent_issues_in_projection": 0, "market_status": "UNKNOWN",
    }
    return main, details


def quota(count, percent):
    return (count * percent + 99) // 100


def composition_bounds(old_size, new_size, old_count, new_count):
    """Границы разницы под двумя предположениями о составах."""
    if not (0 <= old_count <= old_size and 0 <= new_count <= new_size):
        raise ValueError("счетчик выше размера своего списка")
    gap = old_count - new_count
    if new_size <= old_size:
        # Из старого состава удаляется ровно old_size - new_size ключей
        lo = max(0, old_count - new_size)
        hi = min(old_count, old_size - new_size)
    else:
        # В новый состав добавляются ключи, в старом остаются все
        lo = -min(new_count, new_size - old_size)
        hi = -max(0, new_count - old_size)
    return {
        "gap_old_minus_new": gap,
        "nested_membership_effect_lo": lo, "nested_membership_effect_hi": hi,
        "nested_residual_lo": gap - hi, "nested_residual_hi": gap - lo,
        "nested_gap_explainable_by_membership_alone": int(lo <= gap <= hi),
        "unlinked_list_overlap_lo": 0, "unlinked_list_overlap_hi": min(old_size, new_size),
        "unlinked_coverage_overlap_lo": 0, "unlinked_coverage_overlap_hi": min(old_count, new_count),
        "unlinked_coverage_union_lo": max(old_count, new_count),
        "unlinked_coverage_union_hi": old_count + new_count,
        "unlinked_old_covered_nonshared_min": max(0, old_count - new_size),
        "unlinked_old_covered_nonshared_max": old_count,
    }


def compare_early(early, days_by_month, grouped):
    old_rows = by_unique_key(early, "date")
    old_by_month = {day[:7]: row for (day,), row in old_rows.items()}
    if len(old_rows) != len(old_by_month):
        raise ValueError("два старых среза за месяц")
    comparison, targets = [], []
    for month in (shift_month(FIRST, offset) for offset in range(37)):
        current_day = days_by_month[month]
        old = old_by_month[month]
        if current_day != old["date"]:
            raise ValueError(f"даты R101 и R102 расходятся: {month}")
        current = grouped[current_day]
        new_size, old_size = len(current), count_value(old["members"])
        if not new_size or not old_size:
            raise ValueError(f"нет знаменателя для сравнения: {month}")
        for kind in ("close", "bars"):
            for length in COMPARABLE_HORIZONS:
                old_count = count_value(old[f"{kind}{length}"])
                new_count = sum(not row["conflict"] and row[kind] >= length for row in current)
                comparison.append({
                    "month": month, "signal": current_day, "mask": kind, "sessions_including_signal": length,
                    "r101_members": old_size, "r102_members": new_size, "member_gap_old_minus_new": old_size - new_size,
                    "r101_covered": old_count, "r102_covered_same_length": new_count,
                    "r101_ratio": f"{old_count}/{old_size}", "r102_ratio": f"{new_count}/{new_size}",
                    "r101_minus_r102_pp": f"{100 * (old_count * new_size - new_count * old_size) / (old_size * new_size):.6f}",
                    **composition_bounds(old_size, new_size, old_count, new_count),
                    "actual_overlap_status": "UNKNOWN",
                })
        close253 = sum(row["masks"]["close253"] for row in current)
        p_count = sum(row["masks"]["p"] for row in current)
        item = {
            "month": month, "signal": current_day, "members": new_size,
            "close253": close253, "p_count": p_count, "documented_link_count_in_projection": 0,
            "actual_documented_link_count_status": "UNKNOWN",
        }
        for percent in (90, 95):
            required = quota(new_size, percent)
            item[f"required_{percent}pct"] = required
            item[f"unproven_links_to_certify_{percent}pct"] = required
            item[f"price_gap_if_close253_all_verified_{percent}pct"] = max(required - close253, 0)
            item[f"price_gap_if_p_all_verified_{percent}pct"] = max(required - p_count, 0)
        targets.append(item)
    return comparison, targets


def priority_queue(targets, grouped):
    """Очередь запроса документов по архивным обозначениям, без будущих цен."""
    by_series = defaultdict(list)
    for target in targets:
        for record in grouped[target["signal"]]:
            by_series[record["series"]].append((target, record))

    queue = []
    for series, pairs in by_series.items():
        stats = {
            "series": series, "affected_months": len(pairs),
            "first_month": pairs[0][0]["month"], "last_month": pairs[-1][0]["month"],
            "distinct_spells": len({row["spell"] for _, row in pairs}),
            "p_ready_months": sum(row["masks"]["p"] for _, row in pairs),
            "zero_signal_close_months": sum(not row["conflict"] and row["close"] == 0 for _, row in pairs),
            "p_missing_months": sum(not row["masks"]["p"] for _, row in pairs),
            "conflict_months": sum(row["conflict"] for _, row in pairs),
        }
        for percent in (90, 95):
            stats[f"price_ready_link_checks_{percent}pct"] = sum(
                row["masks"]["p"] and target[f"unproven_links_to_certify_{percent}pct"] > 0
                for target, row in pairs
            )
            stats[f"link_and_price_checks_{percent}pct"] = sum(
                not row["masks"]["p"] and not row["conflict"]
                and target[f"price_gap_if_p_all_verified_{percent}pct"] > 0
                for target, row in pairs
            )
        stats["link_status"] = "UNKNOWN"
        stats["absence_evidence"] = "UNKNOWN"
        stats["dependent_status"] = "STOP" if stats["conflict_months"] else "UNKNOWN"
        queue.append(stats)
    queue.sort(key=lambda row: (
        -row["affected_months"],
        -(row["price_ready_link_checks_90pct"] + row["price_ready_link_checks_95pct"]),
        -(row["link_and_price_checks_90pct"] + row["link_and_price_checks_95pct"]),
        row["series"],
    ))
    price_recovery = sorted(
        (row for row in queue if row["link_and_price_checks_90pct"] or row["link_and_price_checks_95pct"]),
        key=lambda row: (
            -(row["link_and_price_checks_90pct"] + row["link_and_price_checks_95pct"]),
            -row["affected_months"], row["series"],
        ),
    )
    recovery_ranks = {row["series"]: rank for rank, row in enumerate(price_recovery, 1)}
    return [
        {"priority": rank, "price_recovery_priority": recovery_ranks.get(row["series"]), **row}
        for rank, row in enumerate(queue, 1)
    ]


def window_coverage(timeline, days_by_month, grouped):
    if [row["month"] for row in timeline] != [shift_month("1971-12", idx) for idx in range(600)]:
        raise ValueError("неполная или повторная 600-месячная ось")
    rows = []
    for years in YEARS:
        window = [row for row in timeline if row[f"y{years}"] == "1"]
        if (len(window) != 12 * years or window[0]["month"] != f"{2021-years}-12"
                or window[-1]["month"] != LAST
                or any(row["return_month"] != shift_month(row["month"], 1) for row in window)):
            raise ValueError(f"несогласованное окно {years}")
        dated = [row for row in window if days_by_month.get(row["month"]) in grouped]
        dates = [row for row in window if row["month"] in days_by_month]
        runs = (
            list(run) for _, run in groupby(
                enumerate(dated), lambda item: month_number(item[1]["month"]) - item[0]
            )
        )
        longest = max(runs, key=len, default=[])
        full_years = Counter(row["return_month"][:4] for row in dated)
        p_counts = [sum(key["masks"]["p"] for key in grouped[days_by_month[row["month"]]]) for row in dated]
        rows.append({
            "years": years, "required": len(window), "first_month": window[0]["month"], "last_month": LAST,
            "calendar_months": len(dates), "archive_signal_months": len(dated),
            "months_calendar_only": len(dates) - len(dated), "months_outside_calendar": len(window) - len(dates),
            "additional_pre1996_12_signals": sum(row["month"] < FIRST for row in dated),
            "p_positive_months": sum(count > 0 for count in p_counts),
            "p_ge16_months": sum(count >= 16 for count in p_counts),
            "p_ge200_months": sum(count >= 200 for count in p_counts),
            "continuous_archive_months": len(longest), "archive_full_return_years": sum(n == 12 for n in full_years.values()),
            "wide_market_ready_years_proven": 0, "wide_market_account_years_completed": 0,
            "market_status": "UNKNOWN", "market_run": "STOP",
        })
    return rows
