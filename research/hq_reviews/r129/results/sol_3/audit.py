"""Проверка месячных когорт и перенос плановых обязательств по XNYS"""

from collections import Counter, defaultdict
from itertools import pairwise
from statistics import median

from r129.results.sol_3.api import END, UNKNOWN, SessionCalendar, assess


DELAYS = (0, 1, 5)
PATH_FIELDS = (
    "paths", "old_entries", "basis_unknown_paths", "cash_terms_unresolved_path_days",
    "cash_unresolved_with_no_dividend_path_days", "entry_dividends_excluded",
    "dividend_candidates_unknown_holder", "claims", "known_amount", "known_payable_date",
    "payable_outside_window", "unknown_payable_date", "distinct_next_open",
)
SCENARIO_FIELDS = (
    "accrued_by_decision", "unknown_amount_by_decision", "plan_elapsed_at_decision",
    "pending_at_decision", "pending_known_amount_at_decision", "pending_unknown_amount_at_decision",
    "unknown_schedule_at_decision", "new_on_shared_session", "new_on_shared_pending",
    "new_on_shared_unknown_schedule", "right_sessions", "right_sessions_after_decision",
    "right_sessions_new_on_shared", "right_censored", "shifted_outside_window",
)


def _windows(frames, month_ends):
    previous = None
    for frame, (old, new) in zip(frames, pairwise(month_ends), strict=True):
        if (frame["start"], frame["day"]) != (old, new):
            raise ValueError(f"{new}: INVALID_FRAME_PAIR")
        if previous is not None:
            yield previous, frame
        previous = frame
    if previous is None or previous["day"] != END:
        raise ValueError("accounts: EXPECTED_RIGHT_EDGE")
    yield previous, None


def _group_rows(frame, following, positions, calendar):
    old, new = frame["start"], frame["day"]
    dates = calendar.days[positions[old]:positions[new] + 1]
    if tuple(frame["span"]) != dates:
        raise ValueError(f"{new}: INVALID_FRAME_SPAN")
    shared = None
    if following is not None:
        prefix = tuple(following["span"][:2])
        target = calendar.days[positions[new]:positions[new] + 2]
        if len(target) != 2 or prefix != target:
            raise ValueError(f"{new}: INVALID_SHARED_SESSION")
        shared = prefix[1]
    days = (*dates[1:], shared) if shared is not None else dates[1:]
    current_days = set(dates[1:])
    actions = [row for row in frame["actions"] if row["day"] in current_days]
    old_rows, new_rows = defaultdict(list), defaultdict(list)
    for row in frame["nominal"]:
        if row["anchor"] == old and row["date"] in current_days:
            old_rows[row["security_id"]].append(row)
    if following is not None:
        actions.extend(row for row in following["actions"] if row["day"] == shared)
        for row in following["nominal"]:
            if row["date"] == shared and row["anchor"] in (old, new):
                group = old_rows if row["anchor"] == old else new_rows
                group[row["security_id"]].append(row)
    return days, shared, actions, old_rows, new_rows


def cohort(frame, following, positions, calendar):
    """Диагностика одного старого якоря с правым краем до общей сессии"""
    days, shared, actions, old_rows, new_rows = _group_rows(frame, following, positions, calendar)
    old, new = frame["start"], frame["day"]
    counts = Counter(paths=len(old_rows))
    claims = []
    for sid, rows in old_rows.items():
        state, records = assess(old, new, sid, days, rows + new_rows.get(sid, []), actions, calendar)
        if state["entry_day"] is not None:
            counts["old_entries"] += 1
            counts["basis_unknown_paths"] += state["basis"] == UNKNOWN
        dividends = {event["day"]: event["ownership"] for event in state["events"]
                     if event["kind"] == "dividend"}
        counts["entry_dividends_excluded"] += sum(o == "ENTRY_EXCLUDED" for o in dividends.values())
        counts["dividend_candidates_unknown_holder"] += sum(o == UNKNOWN for o in dividends.values())
        unresolved = state["cash_terms_unresolved"] or ()
        counts["cash_terms_unresolved_path_days"] += len(unresolved)
        counts["cash_unresolved_with_no_dividend_path_days"] += sum(d not in dividends for d in unresolved)
        for claim in records:
            counts["claims"] += 1
            counts["known_amount"] += claim["amount_usd"] is not None
            outside = "PAYMENT_OUTSIDE_WINDOW" in claim["reason"].split("|")
            counts["known_payable_date"] += claim["payable_on"] is not None
            counts["payable_outside_window"] += outside
            counts["unknown_payable_date"] += claim["payable_on"] is None and not outside
            counts["distinct_next_open"] += (
                claim["next_open"] is not None and claim["next_open"] != claim["first_session"]
            )
            claims.append((sid, claim, outside))
    return shared, counts, claims


def _project(claim, outside, decision, delay, calendar, positions, active, due, amounts):
    end = len(calendar.days)
    start = positions[claim["day"]]
    first = claim["first_session"]
    crosses_right_edge = outside or (claim["payable_on"] is not None
                                     and claim["payable_on"] > calendar.days[-1])
    projected = positions[first] + delay if first is not None else end if crosses_right_edge else None
    known_amount = claim["amount_usd"] is not None
    totals = Counter()
    if start <= decision:
        totals["accrued_by_decision"] += 1
        totals["unknown_amount_by_decision"] += not known_amount
        if projected is None:
            totals["unknown_schedule_at_decision"] += 1
        elif projected <= decision:
            totals["plan_elapsed_at_decision"] += 1
        else:
            totals["pending_at_decision"] += 1
            if known_amount:
                totals["pending_known_amount_at_decision"] += 1
                amounts.append(claim["amount_usd"])
            else:
                totals["pending_unknown_amount_at_decision"] += 1
    else:
        totals["new_on_shared_session"] += 1
        totals["new_on_shared_unknown_schedule"] += projected is None
        totals["new_on_shared_pending"] += projected is not None and projected > start

    if projected is None:
        return totals
    if projected < start:
        raise ValueError("schedule: PAYMENT_SESSION_BEFORE_RIGHT")
    until = min(projected, end)
    active[start] += 1
    active[until] -= 1
    if projected < end:
        due[projected] += 1
    totals["right_sessions"] = until - start
    if start <= decision:
        totals["right_sessions_after_decision"] = max(0, until - decision - 1)
    else:
        totals["right_sessions_new_on_shared"] = until - start
    totals["right_censored"] += projected >= end
    totals["shifted_outside_window"] += first is not None and projected >= end
    return totals


def _usd(amount):
    cents = round(amount * 100)
    return f"{cents // 100}.{cents % 100:02d}"


def analyze(frames, month_ends, sessions):
    calendar = SessionCalendar(sessions)
    positions = {day: i for i, day in enumerate(calendar.days)}
    if not calendar.days or calendar.days[-1] != END or any(d not in positions for d in month_ends):
        raise ValueError("sessions: INCOMPLETE_ANALYSIS_CALENDAR")
    end = len(calendar.days)
    totals, accruals = Counter(), Counter()
    cohort_rows, seen, covered_sessions = [], set(), set()
    active = {delay: [0] * (end + 1) for delay in DELAYS}
    due = {delay: Counter() for delay in DELAYS}
    amounts = {delay: [] for delay in DELAYS}
    scenarios = {delay: Counter() for delay in DELAYS}
    own_at_decision = {delay: Counter() for delay in DELAYS}
    unknown_months = months_with_paths = months_with_entry = 0
    first_observed = None
    for frame, following in _windows(frames, month_ends):
        old, new = frame["start"], frame["day"]
        decision = positions[new]
        shared, counts, claims = cohort(frame, following, positions, calendar)
        totals.update(counts)
        months_with_paths += bool(counts["paths"])
        observed = bool(counts["old_entries"])
        months_with_entry += observed
        unknown_months += not observed
        if observed:
            covered_sessions.update(range(positions[old] + 1, decision + 1))
            if first_observed is None:
                first_observed = old
        current = {delay: Counter() for delay in DELAYS}
        for sid, claim, outside in claims:
            key = sid, claim["day"]
            if key in seen:
                raise ValueError(f"{new}: DUPLICATE_CASH_RIGHT")
            seen.add(key)
            accruals[positions[claim["day"]]] += 1
            for delay in DELAYS:
                current[delay].update(_project(
                    claim, outside, decision, delay, calendar, positions,
                    active[delay], due[delay], amounts[delay],
                ))
        for delay, metrics in current.items():
            scenarios[delay].update(metrics)
            pending = metrics["pending_at_decision"]
            own_at_decision[delay][decision] = pending
            scenarios[delay]["cohorts_with_pending_at_decision"] += bool(pending)
            cohort_rows.append({
                "signal": old, "next_decision": new, "shared_session": shared or UNKNOWN,
                "status": "OBSERVED_S04" if observed else UNKNOWN,
                "reason": "CONDITIONAL_OLD_HOLDER" if observed else "NO_OLD_ENTRY",
                "delay_sessions": delay,
                **{k: counts[k] if observed or k in ("paths", "old_entries") else UNKNOWN
                   for k in PATH_FIELDS},
                **{k: metrics[k] if observed and (shared is not None or not k.startswith("new_on_shared"))
                   else UNKNOWN for k in SCENARIO_FIELDS},
            })

    timeline = []
    balance = Counter()
    first_index = positions[month_ends[0]]
    for i, day in enumerate(calendar.days):
        if i < first_index:
            continue
        row = dict(day=day, cohort_coverage="OBSERVED_S04" if i in covered_sessions else UNKNOWN,
                   cash_rights_accrued=accruals[i])
        for delay in DELAYS:
            balance[delay] += active[delay][i]
            row[f"plan_due_d{delay}"] = due[delay][i]
            row[f"pending_d{delay}"] = balance[delay]
            scenarios[delay]["calendar_sessions_with_pending"] += balance[delay] > 0
            if i in own_at_decision[delay]:
                scenarios[delay]["decision_sessions_with_any_pending"] += balance[delay] > 0
                scenarios[delay]["earlier_cohort_decision_overlaps"] += (
                    balance[delay] - own_at_decision[delay][i]
                )
        timeline.append(row)

    by_delay = {}
    for delay, keys in scenarios.items():
        if sum(r[f"pending_d{delay}"] for r in timeline) != keys["right_sessions"]:
            raise ValueError("calendar: RIGHT_SESSION_TOTAL_MISMATCH")
        if timeline[-1][f"pending_d{delay}"] != keys["right_censored"]:
            raise ValueError("calendar: RIGHT_EDGE_TOTAL_MISMATCH")
        by_delay[str(delay)] = {
            **{metric: keys[metric] for metric in SCENARIO_FIELDS},
            **{metric: keys[metric] for metric in (
                "cohorts_with_pending_at_decision", "calendar_sessions_with_pending",
                "decision_sessions_with_any_pending", "earlier_cohort_decision_overlaps",
            )},
            "median_known_pending_usd_per_initial_share": (
                _usd(median(amounts[delay])) if amounts[delay] else None
            ),
        }
    return dict(
        cohorts=cohort_rows, timeline=timeline,
        summary=dict(
            signals=len(month_ends) - 1, months_with_paths=months_with_paths,
            months_with_old_entry=months_with_entry, months_without_old_entry=unknown_months,
            first_observed_signal=first_observed, first_signal=month_ends[0], right_edge=END,
            calendar_sessions=len(timeline), totals={k: totals[k] for k in PATH_FIELDS},
            scenarios=by_delay, actual_receipt=UNKNOWN, spendable=UNKNOWN, execution="STOP",
        ),
    )
