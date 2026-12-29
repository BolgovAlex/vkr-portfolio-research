"""Свод длинных окон и ретроспективных пересечений H60"""

from collections import Counter
from dataclasses import replace
from hashlib import sha256

from archive import YEARS, month_index, month_text
from joint_pool import LENGTHS, PRICE_WARMUP, SIZE, attaining_slots, counts_of_places, pool_at


VARIANTS = {
    "h12": (12, "base"),
    "h24": (24, "base"),
    "h36": (36, "base"),
    "h60": (60, "base"),
    "h60_one_source": (60, "one_source"),
    "h60_cut2000": (60, "cut2000"),
    "h60_no_spell": (60, "no_spell"),
}
EARLY_END = month_index("1999-12")
PREFIX_PROBES = tuple(map(month_index, ("1996-12", "2001-02", "2021-11")))


def p_flag(value):
    return int(value) if value is not None else None


def member_rows(pools, calendar, core):
    for pool in pools:
        signal = calendar[pool.month].signal.isoformat() if pool.rows is not None else None
        for member in pool.members:
            h = member.base
            yield dict(
                signal=signal, series=member.series, spell=member.spell, p=p_flag(member.p),
                month=month_text(pool.month), scope="Y25" if pool.month in core else "EARLIER_DECISION",
                known_months=h.length,
                first_blocking_month=month_text(h.block_month) if h.block_month is not None else None,
                first_blocking_reason=h.reason, history_status=h.status,
                **{f"h{n}": int(h.supports(n)) if member.p is not None else None for n in LENGTHS},
                h60_no_spell=int(member.no_spell.supports(60)) if member.p is not None else None,
                h60_one_source=int(member.one_source.supports(60)) if member.p is not None else None,
                h60_cut2000=int(member.cut2000.supports(60)) if member.p is not None else None,
                known_no_spell=member.no_spell.length, known_one_source=member.one_source.length,
                reason_one_source=member.one_source.reason, known_cut2000=member.cut2000.length,
            )


def month_row(decision, calendar, pool, sets):
    return dict(
        month=month_text(decision.month), return_month=month_text(decision.return_month), rows=pool.rows,
        p_count=sum(member.p is True for member in pool.members) if pool.rows is not None else None,
        **{variant: len(keys) if keys is not None else None for variant, keys in sets.items()},
        status=pool.status, reason=pool.reason, signal=calendar.signal.isoformat() if calendar else None,
        intervals=calendar.intervals if calendar else None,
        p_unknown=sum(member.p is None for member in pool.members) if pool.rows is not None else None,
        longer_history_end=month_text(decision.month-2),
        market_status="UNKNOWN",
    )


def coverage(months, target):
    months = sorted(set(months))
    spans = []
    for month in months:
        if spans and month == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], month)
        else:
            spans.append((month, month))
    longest = max(spans, key=lambda span: span[1]-span[0], default=None)
    years = sorted(year for year, count in Counter((month+1)//12 for month in months).items() if count == 12)
    return dict(
        months=len(months), first=month_text(months[0]) if months else None,
        last=month_text(months[-1]) if months else None,
        runs=len(spans), longest_months=longest[1]-longest[0]+1 if longest else 0,
        longest_from=month_text(longest[0]) if longest else None,
        longest_to=month_text(longest[1]) if longest else None,
        longest_from_return=month_text(longest[0]+1) if longest else None,
        longest_to_return=month_text(longest[1]+1) if longest else None,
        full_return_years=years, complete_target_sequences=sum(max(0, b-a+2-target) for a, b in spans),
    )


def horizon_tables(archive, month_rows):
    windows, variants, details = [], [], {}
    for years in YEARS:
        axis = [decision.month for decision in archive.decisions if years in decision.horizons]
        adjacency = coverage([m for m in axis if month_rows[m]["rows"] is not None], len(axis))
        info = dict(
            years=years, required=len(axis), first_month=month_text(axis[0]), last_month=month_text(axis[-1]),
            market_status="UNKNOWN", calendar_months=sum(m in archive.dates for m in axis),
            dated_membership_months=adjacency["months"], membership_unknown_months=len(axis)-adjacency["months"],
            dated_rows=sum(month_rows[m]["rows"] or 0 for m in axis),
            dated_full_return_years=len(adjacency["full_return_years"]),
            price_warmup_sessions=PRICE_WARMUP,
            first_required_history_h60=month_text(axis[0]-61),
            last_history_month_at_first_h60=month_text(axis[0]-2),
            market_months_run_in_r102=0, market_years_run_in_r102=0,
        )
        details[years] = {"dated_membership": adjacency, "variants": {}}
        for name in VARIANTS:
            good = [m for m in axis if (month_rows[m][name] or 0) >= SIZE]
            extent = coverage(good, len(axis))
            details[years]["variants"][name] = extent
            variants.append(dict(
                years=years, variant=name, months=extent["months"], first_signal=extent["first"],
                last_signal=extent["last"], runs=extent["runs"], longest_months=extent["longest_months"],
                longest_from=extent["longest_from"], longest_to=extent["longest_to"],
                full_calendar_years=len(extent["full_return_years"]),
                full_return_years="|".join(map(str, extent["full_return_years"])),
                complete_target_sequences=extent["complete_target_sequences"],
            ))
            info[name] = extent["months"]
        windows.append(info)
    return windows, variants, details


def compare_places(months, subset, width):
    out = []
    for i in range(len(months)-width+1):
        block = months[i:i+width]
        sets = [subset[m] for m in block]
        common, maximum, minimum, status = counts_of_places(sets)
        out.append(dict(
            first_month=month_text(block[0]), last_month=month_text(block[-1]), decisions=width,
            status=status, common_series_same_spell=common, max_persistent_places=maximum,
            min_changed_places=minimum,
            min_h60_width=min(map(len, sets)) if common is not None else None,
        ))
    return out


def witnesses(compares, subset):
    examples = []
    for name, rows in compares.items():
        valid = [row for row in rows if row["status"] == "OK"]
        if not valid:
            continue
        selected = min(valid, key=lambda row: row["common_series_same_spell"])
        start, end = map(month_index, (selected["first_month"], selected["last_month"]))
        pools = [subset[m] for m in range(start, end+1)]
        choices = attaining_slots(pools)
        for offset, choice in enumerate(choices):
            for i, (series, spell) in enumerate(choice, 1):
                examples.append(dict(
                    example=name, first_month=selected["first_month"], last_month=selected["last_month"],
                    month=month_text(start+offset), place=i, series=series, spell=spell,
                    persistent=int(i <= selected["max_persistent_places"]),
                ))
    return examples


def check_prefix(archive, pool):
    month = pool.month
    prefix = replace(
        archive,
        dates={key: row for key, row in archive.dates.items() if key <= month},
        series={key: row for key, row in archive.series.items() if key <= month},
        after={key: row for key, row in archive.after.items() if key <= month-2},
    )
    if pool_at(prefix, month) != pool:
        raise ArithmeticError(f"Будущие данные изменили пул {month_text(month)}")
    at = sorted(pool.keys(60))
    fingerprint = sha256("".join(f"{key},{spell}\n" for key, spell in at).encode("utf-8")).hexdigest()
    return dict(month=month_text(month), h60=len(at), sha256=fingerprint, status="PASS")


def starting_history(archive, pool):
    expected = []
    for n in LENGTHS:
        start, end = pool.month-n-1, pool.month-2
        past = list(range(start, end+1))
        dated = sum(m in archive.series for m in past)
        expected.append(dict(
            lookback=n, from_month=month_text(start), to_month=month_text(end),
            archive_calendar_months=sum(m in archive.dates for m in past), dated_membership_months=dated,
            membership_months_missing=n-dated,
            max_supported_suffix=max((r.base.length for r in pool.members if r.base.length is not None), default=None),
            joint=len(pool.keys(n)) if pool.keys(n) is not None else None,
        ))
    return expected


def analyze(archive):
    months, pools, subset = {}, [], {}
    proofs, base_differences = [], []
    dates25 = tuple(t.month for t in archive.decisions if 25 in t.horizons)
    for t in archive.decisions:
        pool = pool_at(archive, t.month)
        pools.append(pool)
        sets = {name: pool.keys(length, mask) for name, (length, mask) in VARIANTS.items()}
        months[t.month] = month_row(t, archive.dates.get(t.month), pool, sets)
        if sets["h60"] is not None:
            base = sets["h60"]
            if not (sets["h60_one_source"] <= base <= sets["h60_no_spell"] and sets["h60_cut2000"] <= base):
                raise ArithmeticError(f"Неверное отношение вариантов пула {month_text(t.month)}")
            if t.month in PREFIX_PROBES:
                proofs.append(check_prefix(archive, pool))
            if t.month in dates25:
                base_differences.append(dict(
                    month=t.month, keys_added_by_no_spell=len(sets["h60_no_spell"]-base),
                    keys_lost_for_one_source=len(base-sets["h60_one_source"]),
                    keys_lost_by_cut2000=len(base-sets["h60_cut2000"]),
                ))
        subset[t.month] = sets["h60"]

    windows, variants, horizon_details = horizon_tables(archive, months)
    compares = {name: compare_places(dates25, subset, width) for name, width in (("adjacent", 2), ("rolling12", 12))}
    first_pool = pools[dates25[0]-archive.decisions[0].month]
    return dict(
        months=[months[t] for t in dates25], earlier_months=[months[t] for t in months if t < dates25[0]],
        pools=pools, dates25=dates25, windows=windows, variants=variants, horizon_details=horizon_details,
        adjacent=compares["adjacent"], rolling12=compares["rolling12"], place_examples=witnesses(compares, subset),
        prefix_checks=proofs, first_signal_history=starting_history(archive, first_pool),
        base_differences=base_differences,
    )
