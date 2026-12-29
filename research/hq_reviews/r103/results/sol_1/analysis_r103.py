"""Свод покрытия и ретроспективных интервалов с 16 общими периодами"""

from collections import Counter
from dataclasses import replace
from hashlib import sha256
from heapq import nlargest

from archive import HORIZONS, month_index, month_text, ordinal
from pools import CUT_1996, WIDTH, cut1996, full_mask, pool_at


LENGTHS = (12, 60, 120)
MODES = ("h60", "h60_one_source", "h60_cut1996", "h60_full_mask", "h60_one_source_full_mask")
PREFIX_PROBES = tuple(map(month_index, ("1975-02", "1996-12", "2021-11")))


def count(keys):
    return len(keys) if keys is not None else None


def overlap(before, now):
    return len(before & now) if before is not None and now is not None else None


def coverage(months, target):
    months = sorted(set(months))
    spans = []
    for month in months:
        if spans and month == spans[-1][1]+1:
            spans[-1] = (spans[-1][0], month)
        else:
            spans.append((month, month))
    longest = max(spans, key=lambda span: span[1]-span[0], default=None)
    full_years = sorted(
        year for year, n in Counter((month+1)//12 for month in months).items() if n == 12
    )
    return dict(
        months=len(months), first=month_text(months[0]) if months else None,
        last=month_text(months[-1]) if months else None, runs=len(spans),
        longest_months=longest[1]-longest[0]+1 if longest else 0,
        longest_from=month_text(longest[0]) if longest else None,
        longest_to=month_text(longest[1]) if longest else None,
        full_return_years=full_years, complete_target_sequences=sum(max(0, b-a+2-target) for a, b in spans),
    )


def compare_issued_controls(decision, pool, cut, mask):
    computed = (pool.rows, pool.p, pool.size, mask, count(cut))
    published = (decision.rows_ref, decision.p_ref, decision.h60_ref, decision.mask_ref, decision.cut_ref)
    if computed != published:
        raise ValueError(f"STOP: контроль покрытия {decision.signal} {computed} вместо {published}")


def month_result(decision, pool, modes, previous, mask):
    month = ordinal(decision.signal)
    return dict(
        signal=decision.signal.isoformat(), return_month=month_text(decision.return_month),
        rows=pool.rows, p=pool.p, h60=pool.size,
        h60_one_source=count(modes["h60_one_source"]), h60_cut1996=count(modes["h60_cut1996"]),
        h60_prev_overlap=overlap(previous.get("h60"), modes["h60"]),
        h60_one_source_prev_overlap=overlap(previous.get("h60_one_source"), modes["h60_one_source"]),
        h60_cut1996_prev_overlap=overlap(previous.get("h60_cut1996"), modes["h60_cut1996"]),
        h60_full_mask=count(modes["h60_full_mask"]),
        h60_one_source_full_mask=count(modes["h60_one_source_full_mask"]),
        previous_signal_month=month_text(month-1) if previous else None,
        status=pool.history_status, reason=pool.history_reason,
        first_missing_history_month=month_text(pool.first_missing) if pool.first_missing is not None else None,
        cut1996_status="UNKNOWN" if modes["h60_cut1996"] is None else "OK",
        cut1996_reason="BEFORE_FULL_CUT_HISTORY" if month-61 < CUT_1996 else pool.history_reason,
        full_mask=int(mask), market_status="UNKNOWN",
    )


def prefix_check(archive, month, original):
    prefix = replace(
        archive,
        dates={m: r for m, r in archive.dates.items() if m <= month},
        features={m: r for m, r in archive.features.items() if m <= month},
        after={m: r for m, r in archive.after.items() if m <= month-2},
    )
    if pool_at(prefix, month) != original:
        raise ArithmeticError(f"STOP: удаление будущего изменило пул {month_text(month)}")
    digest = sha256("".join(f"{key},{spell}\n" for key, spell in sorted(original.keys or ())).encode("utf-8"))
    return dict(month=month_text(month), size=original.size, key_sha256=digest.hexdigest(), status="PASS")


def horizon_summary(axis, months):
    windows, modes, details = [], [], {}
    for years in HORIZONS:
        selected = axis[-12*years:]
        dated = [m for m in selected if months[m]["rows"] is not None]
        observations = dict(
            years=years, required=len(selected), first_month=month_text(selected[0]),
            last_month=month_text(selected[-1]), market_status="UNKNOWN",
            dated_months=len(dated), dated_rows=sum(months[m]["rows"] for m in dated),
            dated_full_calendar_years=len(coverage(dated, len(selected))["full_return_years"]),
            price_history_first_signal_required=month_text(selected[0]-61),
            market_months_run_in_r103=0, market_years_run_in_r103=0,
        )
        details[years] = {}
        for mode in ("p", *MODES):
            ready = [m for m in selected if (months[m][mode] or 0) >= WIDTH]
            unknown = sum(months[m][mode] is None for m in selected)
            result = coverage(ready, len(selected))
            details[years][mode] = result
            observations[f"{mode}_ready"] = result["months"]
            observations[f"{mode}_unknown"] = unknown
            modes.append(dict(
                years=years, mode=mode, ready=result["months"], unknown=unknown,
                first_ready=result["first"], last_ready=result["last"], runs=result["runs"],
                longest_months=result["longest_months"], longest_from=result["longest_from"],
                longest_to=result["longest_to"], full_calendar_years=len(result["full_return_years"]),
                full_return_years="|".join(map(str, result["full_return_years"])),
            ))
        windows.append(observations)
    return windows, modes, details


def streaks_for(ordered_keys):
    """Длина общего последовательного прошлого каждого ключа на конце окна"""
    previous = {}
    streaks = []
    unknown = [0]
    for keys in ordered_keys:
        current = {key: previous.get(key, 0) + 1 for key in keys} if keys is not None else {}
        streaks.append(current)
        unknown.append(unknown[-1] + int(keys is None))
        previous = current
    return streaks, unknown


def supported_suffix(streaks, size=WIDTH):
    if len(streaks) < size:
        return 0
    return nlargest(size, streaks.values())[-1]


def longest_interval(axis, streaks, suffixes, first, size=WIDTH):
    depth, last = 0, None
    for end in range(first, len(axis)):
        possible = min(suffixes[end], end-first+1)
        if possible > depth:
            depth, last = possible, end
    if last is None:
        return None, None, 0, ()
    keys = tuple(sorted(key for key, n in streaks[last].items() if n >= depth))
    if len(keys) < size:
        raise ArithmeticError("STOP: потерян свидетель устойчивого периода")
    return last-depth+1, last, depth, keys


def stability(axis, sets):
    stats, dates, longest_rows, witnesses = [], [], [], []
    profiles = {mode: streaks_for(keys) for mode, keys in sets.items()}
    for years in HORIZONS:
        first = len(axis) - 12*years
        for mode, (streaks, missing) in profiles.items():
            suffixes = [supported_suffix(series) for series in streaks]
            start, end, depth, shared = longest_interval(axis, streaks, suffixes, first)
            yr = month_text(axis[start]+1) if start is not None else None
            until = month_text(axis[end]+1) if end is not None else None
            longest_rows.append(dict(
                years=years, mode=mode, longest_months=depth,
                first_signal=month_text(axis[start]) if start is not None else None,
                last_signal=month_text(axis[end]) if end is not None else None,
                first_return_month=yr, last_return_month=until, common_keys=len(shared) if depth else None,
                status="OK" if depth else "UNKNOWN" if missing[-1] > missing[first] else "STOP",
            ))
            witnesses.extend(
                dict(years=years, mode=mode, place=i, series=key, spell=spell,
                     first_return_month=yr, last_return_month=until)
                for i, (key, spell) in enumerate(shared[:WIDTH], 1)
            )
            for length in LENGTHS:
                counts = Counter()
                for end in range(first+length-1, len(axis)):
                    start = end-length+1
                    complete = missing[end+1] == missing[start]
                    common = sum(n >= length for n in streaks[end].values()) if complete else None
                    status = "UNKNOWN" if common is None else "PASS" if common >= WIDTH else "STOP"
                    counts[status] += 1
                    dates.append(dict(
                        years=years, mode=mode, decisions=length, first_signal=month_text(axis[start]),
                        last_signal=month_text(axis[end]), status=status, common_series_same_spell=common,
                    ))
                stats.append(dict(
                    years=years, mode=mode, decisions=length, windows=sum(counts.values()),
                    sustained_16=counts["PASS"], insufficient=counts["STOP"], unknown=counts["UNKNOWN"],
                ))
    return stats, dates, longest_rows, witnesses


def analyze(archive):
    axis, months = [], {}
    sets = {mode: [] for mode in MODES}
    previous, checks = {}, []
    for decision in archive.decisions:
        month = ordinal(decision.signal)
        pool = pool_at(archive, month)
        mask = full_mask(archive, month)
        cut = cut1996(pool, month)
        compare_issued_controls(decision, pool, cut, mask)
        modes = dict(h60=pool.keys, h60_one_source=pool.one_source, h60_cut1996=cut,
                     h60_full_mask=pool.keys if mask else None,
                     h60_one_source_full_mask=pool.one_source if mask else None)
        axis.append(month)
        months[month] = month_result(decision, pool, modes, previous, mask)
        for mode, keys in modes.items():
            sets[mode].append(keys)
        previous = modes
        if month in PREFIX_PROBES:
            checks.append(prefix_check(archive, month, pool))
    windows, modes, details = horizon_summary(axis, months)
    stable, stable_windows, longest, witnesses = stability(axis, sets)
    return dict(
        months=[months[t] for t in axis], axis=axis, sets=sets, prefix_checks=checks,
        windows=windows, coverage_modes=modes, coverage_details=details,
        stability=stable, stable_windows=stable_windows, longest=longest, persistence_witnesses=witnesses,
    )
