"""Парные ограничения, просадка и длительность превышений долей"""

from collections import defaultdict
from fractions import Fraction as F
from math import ceil

from adapter import BOOKS, CLASSES, CENT_MICRO, PAIRS, need


STOCK_LIMIT = F(4, 5)
ISSUE_LIMIT = F(1, 10)
TURNOVER_MARGIN = F(1, 4)
DRAWDOWN_MARGIN = F(1, 20)


def drawdown_series(rows):
    peak, peak_date = rows[0]["nav_micro"], rows[0]["date"]
    daily = []
    for row in rows:
        nav, today = row["nav_micro"], row["date"]
        if nav >= peak:
            peak, peak_date = nav, today
        drawdown = F(peak - nav, peak)
        weights = row["issue_shares"]
        largest = min(weights, key=lambda sid: (-weights[sid], sid)) if weights else None
        above = sorted(sid for sid, weight in weights.items() if weight > ISSUE_LIMIT)
        daily.append(dict(
            model=row["model"], date=today, phase=row["phase"], nav_micro=nav, peak_nav_micro=peak, peak_date=peak_date,
            drawdown_pp=100 * drawdown, stock_share_pp=100 * row["stock_share"], stock_above=row["stock_share"] > STOCK_LIMIT,
            held_issues=len(weights), issue_excess_count=len(above), issue_excess_ids=" ".join(above),
            largest_issue=largest, largest_issue_share_pp=100 * weights[largest] if largest is not None else F(0),
        ))
    return daily


def episode(day_rows, metric, sid, start, stop, value, threshold):
    dates = day_rows[start:stop]
    max_row = max(dates, key=value)
    return dict(model=max_row["model"], metric=metric, security_id=sid, start=dates[0]["date"], end=dates[-1]["date"],
                start_phase=dates[0]["phase"], sessions=len(dates),
                execution_closes=sum(day["phase"] == "EXECUTION" for day in dates),
                between_closes=sum(day["phase"] == "BETWEEN" for day in dates),
                max_date=max_row["date"], max_share_pp=100 * value(max_row), excess_peak_pp=100 * (value(max_row) - threshold),
                returned_date=day_rows[stop]["date"] if stop < len(day_rows) else None, open_at_end=stop == len(day_rows))


def breach_episodes(day_rows, metric, sid, value, threshold):
    episodes = []
    start = None
    for i, row in enumerate(day_rows):
        if value(row) > threshold:
            if start is None:
                start = i
        elif start is not None:
            episodes.append(episode(day_rows, metric, sid, start, i, value, threshold))
            start = None
    if start is not None:
        episodes.append(episode(day_rows, metric, sid, start, len(day_rows), value, threshold))
    return episodes


def pct(count, denominator):
    return F(100 * count, denominator) if denominator else None


def concentration(rows, daily):
    stocks = breach_episodes(rows, "STOCK_80", "", lambda day: day["stock_share"], STOCK_LIMIT)
    incidents = breach_episodes(rows, "ANY_ISSUE_10", "", lambda day: max(day["issue_shares"].values(), default=F(0)),
                               ISSUE_LIMIT)
    model = rows[0]["model"]
    issues = sorted({sid for row in rows for sid in row["issue_shares"]})
    issue_table = []
    episodes = [*stocks, *incidents]
    for sid in issues:
        runs = breach_episodes(rows, "ISSUE_10", sid, lambda day: day["issue_shares"].get(sid, F(0)), ISSUE_LIMIT)
        episodes.extend(runs)
        count = sum(run["sessions"] for run in runs)
        held = sum(sid in day["issue_shares"] for day in rows)
        issue_table.append(dict(
            model=model, security_id=sid, held_closes=held, exceeded_closes=count, share_of_held_closes_pct=pct(count, held),
            execution_exceeded=sum(run["execution_closes"] for run in runs),
            between_exceeded=sum(run["between_closes"] for run in runs),
            episodes=len(runs), longest=max((run["sessions"] for run in runs), default=0),
            max_share_pp=100 * max(day["issue_shares"].get(sid, F(0)) for day in rows), open_at_end=bool(runs and runs[-1]["open_at_end"]),
        ))
    phases = []
    for phase in ("ALL_TRANSITIONS", "EXECUTION", "BETWEEN"):
        days = [row for row in daily if (row["phase"] != "INITIAL" if phase == "ALL_TRANSITIONS" else row["phase"] == phase)]
        total = len(days)
        stock = sum(row["stock_above"] for row in days)
        any_issue = sum(row["issue_excess_count"] > 0 for row in days)
        held = sum(row["held_issues"] for row in days)
        issue_days = sum(row["issue_excess_count"] for row in days)
        phases.append(dict(
            model=model, phase=phase, closes=total, stock_exceeded_closes=stock, stock_exceeded_pct=pct(stock, total),
            any_issue_exceeded_closes=any_issue, any_issue_exceeded_pct=pct(any_issue, total), held_issue_closes=held,
            exceeded_issue_closes=issue_days, exceeded_issue_pct=pct(issue_days, held),
        ))
    duration = dict(
        model=model, stock_episodes=len(stocks), stock_longest=max((row["sessions"] for row in stocks), default=0),
        any_issue_episodes=len(incidents), any_issue_longest=max((row["sessions"] for row in incidents), default=0),
        separate_issue_episodes=sum(row["episodes"] for row in issue_table),
        separate_issue_longest=max((row["longest"] for row in issue_table), default=0),
    )
    return phases, issue_table, episodes, duration


def turnover_classes(rows, batches):
    fee_controls = {(row["model"], row["signal"]): row["nav_before_from_after_micro"] for row in batches}
    result = []
    for model in BOOKS:
        own = [row for row in rows if row["model"] == model]
        for kind in (*CLASSES, "refused"):
            selected = [row for row in own if row["category"] == kind]
            result.append(dict(
                model=model, category=kind, lines=len(selected), gross_micro=sum(row["gross_micro"] for row in selected),
                fee_micro=sum(row["fee_micro"] for row in selected),
                turnover_s01=sum((F(row["gross_micro"], fee_controls[model, row["signal"]]) for row in selected), F(0)),
            ))
    return result


def annual_books(batches, executions, daily):
    result = {}
    for model in BOOKS:
        own = [row for row in batches if row["model"] == model]
        selected = [row for row in daily if row["model"] == model]
        reference_draw = max(selected, key=lambda row: row["drawdown_pp"])
        result[model] = dict(
            model=model, batches=len(own), transitions=len(selected) - 1, start=selected[0]["date"], end=selected[-1]["date"],
            start_nav_micro=selected[0]["nav_micro"], end_nav_micro=selected[-1]["nav_micro"],
            **{field: sum(row[field] for row in own) for field in ("buy_micro", "sell_micro", "turnover_micro", "fee_micro",
                                                                 "orders", "filled", "refused", "turnover_s01",
                                                                 "turnover_from_signal", "turnover_from_initial")},
            partial=sum(row["model"] == model and 0 < abs(row["filled"]) < abs(row["sent"]) for row in executions),
            max_drawdown=reference_draw["drawdown_pp"] / 100,
            peak=reference_draw["peak_date"], trough=reference_draw["date"],
            peak_nav_micro=reference_draw["peak_nav_micro"], trough_nav_micro=reference_draw["nav_micro"],
        )
    return result


def turnover_path(batches, left, right):
    left_rows = [row for row in batches if row["model"] == left]
    right_rows = [row for row in batches if row["model"] == right]
    cumulative, initial, signal_base = F(0), F(0), F(0)
    above = False
    result = []
    for a, b in zip(left_rows, right_rows, strict=True):
        need((a["signal"], a["execution"]) == (b["signal"], b["execution"]), f"pairs/{left}-{right}", "разные партии")
        increment = a["turnover_s01"] - b["turnover_s01"]
        cumulative += increment
        initial += a["turnover_from_initial"] - b["turnover_from_initial"]
        signal_base += a["turnover_from_signal"] - b["turnover_from_signal"]
        now_above = cumulative > TURNOVER_MARGIN
        event = "CROSS_UP" if now_above and not above else "RETURN" if above and not now_above else ""
        result.append(dict(
            pair=f"{left}-{right}", signal=a["signal"], execution=a["execution"], left_batch_micro=a["turnover_micro"],
            right_batch_micro=b["turnover_micro"], increment_pp=100 * increment, cumulative_s01_pp=100 * cumulative,
            cumulative_from_signal_pp=100 * signal_base, cumulative_from_initial_pp=100 * initial,
            above_reference=now_above, event=event,
        ))
        above = now_above
    return result


def nominal_lower_bound(batches, reduction):
    """Точный нижний предел номинала при неизменных знаменателях и объемах контроля"""
    remaining, lower = reduction, F(0)
    parts = []
    for row in sorted(batches, key=lambda row: (row["nav_before_from_after_micro"], row["execution"])):
        if not remaining:
            break
        normalized = min(remaining, row["turnover_s01"])
        if normalized:
            micro = normalized * row["nav_before_from_after_micro"]
            lower += micro
            remaining -= normalized
            parts.append(dict(signal=row["signal"], execution=row["execution"], removed_turnover_pp=100 * normalized,
                              removed_nominal_micro=micro, denominator_micro=row["nav_before_from_after_micro"]))
    need(not remaining, "turnover_reduction", "заданная отсечка выше полного оборота кандидата")
    return lower, parts


def pair_limits(books, batches):
    summary, paths, reductions = [], [], []
    for left, right in PAIRS:
        a, b = books[left], books[right]
        pair = f"{left}-{right}"
        path = turnover_path(batches, left, right)
        paths.extend(path)
        gap = a["turnover_s01"] - b["turnover_s01"]
        dd_gap = a["max_drawdown"] - b["max_drawdown"]
        needed = max(F(0), gap - TURNOVER_MARGIN)
        own = [row for row in batches if row["model"] == left]
        lower, parts = nominal_lower_bound(own, needed)
        reductions.extend(dict(pair=pair, **item) for item in parts)
        times = {event: " ".join(row["execution"] for row in path if row["event"] == event)
                 for event in ("CROSS_UP", "RETURN")}
        summary.append(dict(
            pair=pair, turnover_left_pp=100 * a["turnover_s01"], turnover_right_pp=100 * b["turnover_s01"],
            turnover_gap_pp=100 * gap, turnover_threshold_pp=100 * TURNOVER_MARGIN,
            turnover_margin_pp=100 * (TURNOVER_MARGIN - gap), turnover_status="PASS" if gap <= TURNOVER_MARGIN else "FAIL",
            turnover_gap_from_signal_pp=100 * (a["turnover_from_signal"] - b["turnover_from_signal"]),
            turnover_gap_from_initial_pp=100 * (a["turnover_from_initial"] - b["turnover_from_initial"]),
            first_crossing=next((row["execution"] for row in path if row["event"] == "CROSS_UP"), None),
            upward_crossings=times["CROSS_UP"], returns_within_cumulative_limit=times["RETURN"],
            drawdown_left_pp=100 * a["max_drawdown"], drawdown_right_pp=100 * b["max_drawdown"],
            drawdown_gap_pp=100 * dd_gap, drawdown_threshold_pp=100 * DRAWDOWN_MARGIN,
            drawdown_margin_pp=100 * (DRAWDOWN_MARGIN - dd_gap),
            drawdown_status="PASS" if dd_gap <= DRAWDOWN_MARGIN else "FAIL",
            minimum_reduction_pp=100 * needed, minimum_reduction_nominal_micro=lower,
            minimum_reduction_nominal_cents=ceil(lower / CENT_MICRO),
            annual_var_status="UNKNOWN", annual_es_status="UNKNOWN", newly_selected_at_10bp_status="UNKNOWN",
        ))
    return summary, paths, reductions


def diagnostics(audited):
    daily, concentration_rows, issuer_rows, episodes, durations = [], [], [], [], []
    for model in BOOKS:
        path = [row for row in audited["snapshots"] if row["model"] == model]
        metrics = drawdown_series(path)
        by_phase, by_issue, runs, duration = concentration(path, metrics)
        daily.extend(metrics)
        concentration_rows.extend(by_phase)
        issuer_rows.extend(by_issue)
        episodes.extend(runs)
        durations.append(duration)
    books = annual_books(audited["batches"], audited["executions"], daily)
    paired, prefixes, reductions = pair_limits(books, audited["batches"])
    return dict(
        daily=daily, books=list(books.values()), limits=paired, turnover_path=prefixes, reduction_parts=reductions,
        turnover_classes=turnover_classes(audited["executions"], audited["batches"]), concentration=concentration_rows,
        issue_limits=issuer_rows, breach_episodes=episodes, durations=durations,
    )
