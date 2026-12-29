"""Свод ширины, непрерывности и смены состава совместных пулов"""

from collections import Counter
from dataclasses import replace
from hashlib import sha256

from archive import YEARS, month_index, month_text
from joint_pool import (
    ISSUES, LOOKBACKS, MIN_EQUITY_ISSUES, PRICE_WARMUP_SESSIONS, equity_cap, pool_at,
    rank_cap, required_replacements,
)

PREFIX_PROBES = tuple(map(month_index, ("2002-04", "2007-05", "2021-11")))


def threshold(count, target, status):
    if count is None:
        return "UNKNOWN"
    if count >= target:
        return "PASS"
    return "UNKNOWN" if status == "PARTIAL" else "STOP"


def month_row(archive, cal, pool, keys):
    cohort = archive.cohorts.get(cal.month)
    current = archive.features.get(cal.month)
    row = dict(
        month=month_text(cal.month), return_month=month_text(cal.return_month),
        signal_date=cohort.signal_date.isoformat() if cohort else None,
        signal_at_utc=cohort.cutoff.isoformat() if cohort and cohort.cutoff else None,
        status=pool.status, reason=pool.cause, history_end=month_text(pool.history_end),
        membership_cohort=cohort.kind if cohort else None,
        expected_cohort_positions=cohort.expected if cohort else None,
        dated_keys=len(current) if current is not None else None,
        price7=len(pool.members) if pool.status != "UNKNOWN" else None,
        price7_unknown=pool.current_price7_unknown, cash_under_weight_caps="FEASIBLE",
        observed_covariance_rank="UNKNOWN",
    )
    for size, members in keys.items():
        count = len(members) if members is not None else None
        cap = equity_cap(count) if count is not None else None
        row.update({
            f"joint{size}": count,
            f"width16_{size}": threshold(count, ISSUES, pool.status),
            f"equity80_{size}": threshold(count, MIN_EQUITY_ISSUES, pool.status),
            f"stock_cap_{size}": cap,
            f"cash_floor_{size}": 1 - cap if cap is not None else None,
            f"rank_cap16_{size}": rank_cap(size),
        })
    return row


def pool_rows(pool, signal_date):
    for member in pool.members:
        incomplete = not member.eligible(LOOKBACKS[-1])
        yield dict(
            signal_date=signal_date, security_id=member.security, month=month_text(pool.month),
            known_months=member.known_months,
            first_missing_month=month_text(member.gap_month) if incomplete else None,
            first_missing_reason=member.gap_reason if incomplete else None,
            **{f"joint{size}": int(member.eligible(size)) for size in LOOKBACKS},
        )


def transition(previous_month, month, size, before, now, next_snapshot):
    available = before is not None and now is not None and next_snapshot is not None
    if available:
        common = len(before & now)
        lost = len(before) - common
        added = len(now) - common
        surviving_snapshot = len(before & next_snapshot.keys())
        both = len(before) >= ISSUES and len(now) >= ISSUES
    else:
        common = lost = added = surviving_snapshot = both = None
    return dict(
        previous_month=month_text(previous_month) if previous_month is not None else None,
        month=month_text(month), lookback=size, status="OK" if available else "UNKNOWN",
        prev_joint=len(before) if before is not None else None,
        joint=len(now) if now is not None else None,
        overlap=common, lost=lost, added=added, both_width16=both,
        minimum_replacements=required_replacements(common) if both else None,
        replacements_status=("OK" if both else "NOT_APPLICABLE") if available else "UNKNOWN",
        retained_if_future_snapshot=surviving_snapshot,
        lost_if_future_snapshot=len(before) - surviving_snapshot if available else None,
        clips_16_if_future_snapshot=len(before) >= ISSUES > surviving_snapshot if available else None,
        retained_if_future_joint=common,
        clips_16_if_future_joint=len(before) >= ISSUES > common if available else None,
    )


def runs(months):
    spans = []
    for month in sorted(set(months)):
        if spans and month == spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], month)
        else:
            spans.append((month, month))
    return spans


def coverage(months, target):
    months = sorted(set(months))
    spans = runs(months)
    longest = max(spans, key=lambda span: span[1] - span[0], default=None)
    returns_by_year = Counter((month + 1) // 12 for month in months)
    full_years = sorted(year for year, count in returns_by_year.items() if count == 12)
    return dict(
        months=len(months), runs=len(spans),
        first=month_text(spans[0][0]) if spans else None,
        last=month_text(spans[-1][1]) if spans else None,
        longest_months=longest[1]-longest[0]+1 if longest else 0,
        longest_first=month_text(longest[0]) if longest else None,
        longest_last=month_text(longest[1]) if longest else None,
        longest_first_return=month_text(longest[0]+1) if longest else None,
        longest_last_return=month_text(longest[1]+1) if longest else None,
        complete_return_years=full_years,
        complete_target_sequences=sum(max(0, last-first+2-target) for first, last in spans),
    )


def window_rows(calendar, months):
    out, details = [], []
    for years in YEARS:
        axis = [cal.month for cal in calendar if years in cal.windows]
        first, last = axis[0], axis[-1]
        selected = [(m, months[m]) for m in axis]
        raw_months = [m for m, row in selected if row["dated_keys"] is not None]
        raw = coverage(raw_months, len(axis))
        row = dict(
            years=years, required=len(axis), first_month=month_text(first), last_month=month_text(last),
            market_status="UNKNOWN", first_return_month=month_text(first+1), last_return_month=month_text(last+1),
            dated_months=raw["months"], months_without_dated_layer=len(axis)-raw["months"],
            dated_keys=sum(m["dated_keys"] or 0 for _, m in selected),
            dated_longest_months=raw["longest_months"],
            dated_complete_return_years=len(raw["complete_return_years"]),
            market_months_run_in_r101=0, market_years_run_in_r101=0,
            price_warmup_sessions=PRICE_WARMUP_SESSIONS,
        )
        stats = {"dated": raw, "joint": {}}
        for size in LOOKBACKS:
            good = [m for m, point in selected if point[f"width16_{size}"] == "PASS"]
            cov = coverage(good, len(axis))
            stats["joint"][size] = cov
            row.update({
                f"joint{size}": cov["months"],
                f"runs{size}": cov["runs"],
                f"first_joint{size}": cov["first"],
                f"longest_months{size}": cov["longest_months"],
                f"longest_first{size}": cov["longest_first"],
                f"longest_last{size}": cov["longest_last"],
                f"complete_return_years{size}": len(cov["complete_return_years"]),
                f"complete_target_sequences{size}": cov["complete_target_sequences"],
                f"history_first_for_start{size}": month_text(first-size-1),
            })
        out.append(row)
        details.append(stats)
    return out, details


def transition_stats(transitions):
    summary = {}
    for size in LOOKBACKS:
        rows = [r for r in transitions if r["lookback"] == size and r["status"] == "OK"]
        eligible = [r for r in rows if r["both_width16"]]
        forced = [r for r in eligible if r["minimum_replacements"] > 0]
        clipped = [r for r in rows if r["clips_16_if_future_snapshot"]]
        summary[size] = dict(
            comparisons=len(rows), both_width16=len(eligible),
            switches_with_forced_replacements=len(forced),
            maximum_minimum_replacements=max((r["minimum_replacements"] for r in eligible), default=None),
            forced_examples=forced,
            lost_from_future_snapshot_total=sum(r["lost_if_future_snapshot"] for r in rows),
            clipped_by_future_snapshot=len(clipped), future_snapshot_examples=clipped,
            clipped_by_future_joint=sum(r["clips_16_if_future_joint"] for r in rows),
        )
    return summary


def prefix_witness(archive, month, pool):
    """Фиксирует результат при удалении сигналов и меток, которых эта отсечка не использует"""
    c = archive.cohorts[month]
    restricted = replace(
        archive,
        cohorts={key: row for key, row in archive.cohorts.items() if key <= month},
        features={key: rows for key, rows in archive.features.items() if key <= month},
        labels={
            key: {security: label for security, label in rows.items()
                  if label.available_at is not None and label.available_at < c.cutoff}
            for key, rows in archive.labels.items() if key <= month - 2
        },
    )
    verified = pool_at(restricted, month)
    if verified != pool:
        raise ArithmeticError(f"Изменилась история при удалении будущего {month_text(month)}")
    hashes = {
        str(size): sha256("".join(f"{key}\n" for key in sorted(pool.keys(size))).encode("utf-8")).hexdigest()
        for size in LOOKBACKS
    }
    return dict(month=month_text(month), signal_date=c.signal_date.isoformat(),
                cutoff_utc=c.cutoff.isoformat(), status="PASS", sorted_key_sha256=hashes)


def analyze(archive):
    months, member_rows, transitions = {}, [], []
    previous_month = None
    previous_keys = {}
    proof_cases = {}
    for cal in archive.calendar:
        month = cal.month
        pool = pool_at(archive, month)
        keys = {size: pool.keys(size) for size in LOOKBACKS}
        row = month_row(archive, cal, pool, keys)
        months[month] = row
        member_rows.extend(pool_rows(pool, row["signal_date"]))
        transitions.extend(
            transition(previous_month, month, size, previous_keys.get(size), keys[size],
                       archive.features.get(month))
            for size in LOOKBACKS
        )
        if row["status"] == "OK" and month in PREFIX_PROBES:
            proof_cases[month] = pool
        previous_month, previous_keys = month, keys
    windows, window_stats = window_rows(archive.calendar, months)
    witnesses = [prefix_witness(archive, month, pool) for month, pool in proof_cases.items()]
    return dict(
        months=list(months.values()), pool=member_rows, windows=windows, transitions=transitions,
        window_stats=window_stats, prefix_witnesses=witnesses,
        transition_stats=transition_stats(transitions),
    )
