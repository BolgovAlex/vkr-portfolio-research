"""Наблюдаемые части сроков и точные границы среднего на календаре"""

from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction

HQ = "research/hq_reviews"
R25 = f"{HQ}/r25"
ACTIONS = f"{R25}/results/terra_b/final"
CAP = 30
GROUPS = ("ALL", "ACTIVE", "OTHER")


def group_rows(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[field]].append(row)
    return grouped


def calendar_report(root, common, rules):
    grid = common.calendar()
    universe = group_rows(common.read(root / R25 / "inputs/universe.csv"), "signal")
    cover = group_rows(common.read(root / ACTIONS / "coverage.csv"), "date")
    events = group_rows(common.read(root / ACTIONS / "events.csv"), "date")
    sessions = [day for days, _ in grid.values() for day in days]
    signals = list(grid)
    index = {day: i for i, day in enumerate(sessions)}
    for rows, label in ((cover, "coverage"), (events, "events")):
        extra = sorted(rows.keys() - index.keys())
        if extra:
            raise rules.ContractError("STOP", f"{label}/{extra[0]}", "OFF_CALENDAR_RECORD")
    completeness, evidence = [], []
    for signal, (days, ids) in grid.items():
        names = universe[signal]
        membership = {r["security_id"]: "ACTIVE" if r["active"] == "1" else "OTHER" for r in names}
        rates = Counter(membership.values())
        for day in days:
            keys, register, metadata = rules.tape(signal, day, names, cover[day], events.get(day, []))
            rules.require(keys == set(ids), f"{signal}/{day}", "UNIVERSE_MISMATCH")
            registered = Counter(membership[r["security_id"]] for r in register)
            completeness.append(dict(signal=signal, date=day, **metadata, active_keys=rates["ACTIVE"],
                                     other_keys=rates["OTHER"], active_no_source_row=rates["ACTIVE"] - registered["ACTIVE"],
                                     other_no_source_row=rates["OTHER"] - registered["OTHER"]))
            for event in register:
                terms = rules.event_terms(event)
                evidence.append(wait_row(event, terms, membership[event["security_id"]], sessions, index, signals))
    return evidence, completeness, signals


def days_between(origin, later):
    return (date.fromisoformat(later) - date.fromisoformat(origin)).days


def wait_row(event, terms, activity, sessions, index, signals):
    origin = event["date"]
    start = index[origin]
    followup = len(sessions) - 1 - start
    row = dict(signal=event["signal"], activity=activity, origin=origin, security_id=event["security_id"],
               symbol=event["source_symbol"], event_type=event["event_type"], source_status=event["source_status"],
               source_grade=event["cash_source_grade"], terms_status=terms.status, issue=terms.reason,
               rate_micro_per_share="UNKNOWN", scope="UNKNOWN_TERMS", planned="UNKNOWN", calendar_rule="UNKNOWN",
               pay_close="UNKNOWN", spend_open="UNKNOWN", pay_status="UNKNOWN", spend_status="UNKNOWN",
               pay_sessions="UNKNOWN", spend_sessions="UNKNOWN", pay_calendar_days="UNKNOWN", spend_calendar_days="UNKNOWN",
               pay_min_sessions="UNKNOWN", spend_min_sessions="UNKNOWN", followup_sessions=followup,
               pay_lo30="UNKNOWN", pay_hi30="UNKNOWN", spend_lo30="UNKNOWN", spend_hi30="UNKNOWN",
               plan_to_close_days="UNKNOWN", signals_missed="UNKNOWN", missed_dates="UNKNOWN",
               first_eligible_signal="UNKNOWN", actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
    if terms.status != "OK":
        return row

    plan, amount = terms.planned, terms.per_share_micro
    at = bisect_left(sessions, plan)
    paid = at < len(sessions)
    open_seen = at + 1 < len(sessions)
    pay = sessions[at] if paid else "OUTSIDE_CALENDAR"
    spend = sessions[at + 1] if open_seen else "OUTSIDE_CALENDAR"
    passed = [signal for signal in signals if origin <= signal and (not paid or signal < pay)]
    eligible = next((signal for signal in signals if paid and signal >= pay), "OUTSIDE_SIGNALS")
    pay_low = at - start
    spend_low = pay_low + 1
    row.update(rate_micro_per_share=amount, scope="POSITIVE_RIGHT" if amount else "ZERO_RIGHT", planned=plan,
               calendar_rule=("AFTER_HORIZON" if not paid else "ON_SESSION" if plan == pay else "NEXT_SESSION"),
               pay_close=pay, spend_open=spend, pay_status="COMPLETE" if paid else "RIGHT_CENSORED",
               spend_status="COMPLETE" if open_seen else "RIGHT_CENSORED",
               pay_sessions=pay_low if paid else "UNKNOWN", spend_sessions=spend_low if open_seen else "UNKNOWN",
               pay_calendar_days=days_between(origin, pay) if paid else "UNKNOWN",
               spend_calendar_days=days_between(origin, spend) if open_seen else "UNKNOWN",
               pay_min_sessions=pay_low, spend_min_sessions=spend_low,
               pay_lo30=min(CAP, pay_low), pay_hi30=min(CAP, pay_low) if paid else CAP,
               spend_lo30=min(CAP, spend_low), spend_hi30=min(CAP, spend_low) if paid else CAP,
               plan_to_close_days=days_between(plan, pay) if paid else "UNKNOWN",
               signals_missed=len(passed), missed_dates=" ".join(passed), first_eligible_signal=eligible)
    return row


def fraction(total, count):
    return str(Fraction(total, count)) if count else "UNKNOWN"


def summarize(evidence, coverage, signals):
    rows = []
    by_signal = group_rows(evidence, "signal")
    daily_by_signal = group_rows(coverage, "signal")
    for signal in ("ALL", *signals):
        scope = evidence if signal == "ALL" else by_signal[signal]
        tape = coverage if signal == "ALL" else daily_by_signal[signal]
        for group in GROUPS:
            source = [r for r in scope if group == "ALL" or r["activity"] == group]
            explicit_empty = sum(sum(row[f"{kind.lower()}_no_source_row"] for kind in GROUPS[1:] if group in ("ALL", kind))
                                 for row in tape)
            population = [r for r in source if r["scope"] == "POSITIVE_RIGHT"]
            zero = sum(r["scope"] == "ZERO_RIGHT" for r in source)
            missing = len(source) - len(population) - zero
            for phase in ("pay", "spend"):
                full = [r[f"{phase}_sessions"] for r in population if r[f"{phase}_status"] == "COMPLETE"]
                lower, upper = (sum(r[f"{phase}_{edge}30"] for r in population) for edge in ("lo", "hi"))
                restricted = fraction(sum(min(CAP, wait) for wait in full), len(full))
                msg = "UNKNOWN"
                if full:
                    avg = Fraction(restricted)
                    msg = ("BELOW_BOUND" if avg < Fraction(lower, len(population)) else
                           "ABOVE_BOUND" if avg > Fraction(upper, len(population)) else "WITHIN_BOUND")
                rows.append(dict(window_signal=signal, activity=group, phase=phase, registered=len(source),
                                 no_source_row=explicit_empty, unknown_terms=missing, zero_rights=zero,
                                 positive_rights=len(population), completed=len(full), censored=len(population) - len(full),
                                 shifted_non_session=sum(r["calendar_rule"] == "NEXT_SESSION" for r in population),
                                 completed_mean_sessions=fraction(sum(full), len(full)), completed_only_mean_30=restricted,
                                 mean_30_lower=fraction(lower, len(population)), mean_30_upper=fraction(upper, len(population)),
                                 lower_sum_sessions=lower, upper_sum_sessions=upper, completed_only_vs_bounds=msg))
    return rows


def distributions(evidence, signals):
    duration, missed = Counter(), Counter()
    for r in evidence:
        if r["scope"] != "POSITIVE_RIGHT":
            continue
        for group in ("ALL", r["activity"]):
            missed[group, r["signals_missed"]] += 1
            for phase in ("pay", "spend"):
                duration[group, phase, r[f"{phase}_status"], r[f"{phase}_min_sessions"]] += 1
    waits = [dict(activity=a, phase=p, status=s, sessions_or_lower_bound=i, events=n)
             for (a, p, s, i), n in sorted(duration.items())]
    missed_histogram = [dict(activity=a, signals_missed=i, events=n) for (a, i), n in sorted(missed.items())]
    per_signal = []
    for signal in signals:
        eligible = [r for r in evidence if r["origin"] <= signal]
        for group in GROUPS:
            sample = [r for r in eligible if group == "ALL" or r["activity"] == group]
            per_signal.append(dict(signal=signal, activity_at_origin=group, rights_not_in_cash=sum(
                r["scope"] == "POSITIVE_RIGHT" and signal in r["missed_dates"].split() for r in sample),
                unknown_terms_origin_by_signal=sum(r["scope"] == "UNKNOWN_TERMS" for r in sample)))
    return waits, missed_histogram, per_signal
