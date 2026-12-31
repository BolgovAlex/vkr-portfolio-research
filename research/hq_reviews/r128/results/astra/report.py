"""Агрегаты по уникальным стартам и окнам, с отдельной диагностикой отбора"""

from collections import Counter

from r128.results.astra import measures as m
from r128.results.astra.joint import joint_repair


def records(counts, **info):
    members = m.sample(counts, "consensus", "members").n
    for series in m.SERIES:
        for screen in m.SCREENS:
            q = m.sample(counts, series, screen)
            yield dict(**info, series=series, screen=screen, members=members,
                       excluded=members-q.n, raw_answers=q.known+q.conflict,
                       **m.describe(counts, series, screen))


def _known_status(sample):
    if not sample.known:
        return "UNKNOWN"
    difference = sample.positive * 2 - sample.known
    return "ABOVE" if difference > 0 else ("BELOW" if difference < 0 else "EQUAL")


def one_window(part, plan):
    counts = m.collect(x["counts"] for x in part)
    focus = [x for x in part if x["priority"]]
    focused = m.collect(x["counts"] for x in focus)
    stamp = dict(asof=plan["asof"], start=part[0]["start"], end=part[-1]["end"],
                 first_session=part[0]["first_session"], signal_first=plan["signal_first_session"],
                 priority_months=len(focus))
    windows, repair = [], []
    for r in records(counts, **stamp):
        series, screen = r["series"], r["screen"]
        sample = m.sample(counts, series, screen)
        priority = m.sample(focused, series, screen)
        eligible = [m.sample(x["counts"], series, screen) for x in part]
        minimum = min(range(60), key=lambda i: eligible[i].known)
        windows.append(dict(**r, empty=sum(not s.known for s in eligible),
                            minimum=eligible[minimum].known, worst_start=part[minimum]["start"],
                            known_only=_known_status(sample),
                            priority_n=priority.n, priority_usable=priority.known,
                            priority_missing=priority.missing, priority_conflict=priority.conflict,
                            priority_status=priority.status))
        # Пропуски выбранной версии. Конфликты остаются неразрешенными
        all_missing = sample.repair(sample.missing)
        subset = sample.repair(priority.missing)
        repair.append(dict(asof=plan["asof"], series=series, screen=screen,
                           members=r["members"], excluded=r["excluded"], n=sample.n,
                           status=sample.status, usable=sample.known, conflict=sample.conflict,
                           **all_missing, priority_available=priority.missing,
                           priority_above_possible=subset["above_possible"],
                           priority_below_possible=subset["below_possible"]))
    return windows, repair


def summarize(subset, fixes, group, series, screen):
    def total(key):
        return sum(x[key] for x in subset)

    def number(key, value):
        return sum(x[key] == value for x in subset)

    unresolved = [r for r in fixes if r["status"] == "UNKNOWN"]
    return dict(group=group, series=series, screen=screen, windows=len(subset),
                above=number("status", "ABOVE"), below=number("status", "BELOW"),
                equal=number("status", "EQUAL"), unknown=number("status", "UNKNOWN"),
                known_only_above=number("known_only", "ABOVE"),
                known_only_below=number("known_only", "BELOW"),
                stay_above=number("stay_status", "ABOVE"), stay_below=number("stay_status", "BELOW"),
                stay_unknown=number("stay_status", "UNKNOWN"), changes=total("status_changed"),
                strict_gained=total("strict_gained"), strict_lost=total("strict_lost"),
                reversed=total("reversed"), complete60=number("empty", 0),
                priority_only_above=number("priority_status", "ABOVE"),
                priority_only_below=number("priority_status", "BELOW"),
                can_above=sum(x["above_possible"] for x in unresolved),
                can_below=sum(x["below_possible"] for x in unresolved),
                priority_can_above=sum(x["priority_above_possible"] for x in unresolved),
                priority_can_below=sum(x["priority_below_possible"] for x in unresolved))


def build(months, plans):
    monthly, windows, repair, totals, summary = [], [], [], [], []
    for x in months:
        monthly.extend(records(x["counts"], start=x["start"], end=x["end"], sessions=x["sessions"],
                               first_session=x["first_session"], priority=int(x["priority"])))
    for i, plan in enumerate(plans):
        rows, fix = one_window(months[i:i+60], plan)
        windows.extend(rows)
        repair.extend(fix)
    for name, subset in (("UNIQUE", months), ("FIRST", months[:60]),
                         ("PRIORITY", [x for x in months if x["priority"]]),
                         ("OTHER", [x for x in months if not x["priority"]])):
        totals.extend(records(m.collect(x["counts"] for x in subset), group=name, intervals=len(subset)))

    for series in m.SERIES:
        for screen in m.SCREENS:
            for name, flag in (("ALL", None), ("WITH_PRIORITY", True), ("NO_PRIORITY", False)):
                rows = [r for r in windows if r["screen"] == screen and r["series"] == series
                        and (flag is None or bool(r["priority_months"]) == flag)]
                dates = {x["asof"] for x in rows}
                fixes = [r for r in repair if r["screen"] == screen and r["series"] == series
                         and r["asof"] in dates]
                summary.append(summarize(rows, fixes, name, series, screen))
    return dict(months=monthly, windows=windows, totals=totals, recovery=repair, direction=summary)


def pick(table, **keys):
    row, = (r for r in table if all(r[k] == value for k, value in keys.items()))
    return row


def results(tables, months, plans):
    def total(group, screen):
        return pick(tables["totals"], group=group, series="consensus", screen=screen)

    base = total("UNIQUE", "members")
    full = total("UNIQUE", "full_id")
    first = total("FIRST", "full_id")
    priority = total("PRIORITY", "members")
    counts = Counter()
    for x in months:
        counts.update(x["before"])
    levels = ["members", "eight", "full", "eight_id", "full_id"]
    tables["joint"], scenario = joint_repair(tables)
    return {
        "scope": "US_DATED_INDEX_ARCHIVE", "periods": len(months), "decisions": len(plans),
        "pairs_per_decision": 60, "first_signal": plans[0]["asof"], "last_signal": plans[-1]["asof"],
        "physical_prefix_through": months[59]["end"], "prefix_equal": True,
        "r127_pairs_and_decisions_match": True, "priority_intervals": priority["intervals"],
        "priority_missing": priority["missing"], "members": base["n"],
        "any_response_r127": base["raw_answers"], "no_answer": base["missing"],
        "disagreement": base["conflict"], "opposite": counts["opposite"],
        "zero_conflict": counts["zero_conflict"], "resolved": base["usable"],
        "unique_full_id": full, "first_full_id": first,
        "full_id_after_repair": full["usable"] + full["missing"],
        "joint_recovery_full_id": scenario,
        "directions": {v: {s: pick(tables["direction"], group="ALL", series=v, screen=s)
                            for s in levels} for v in m.SERIES},
        "strict_admission": "STOP", "broad_market": "STOP", "extra": "NOT_SUPPLIED",
        "publication_time": "UNKNOWN", "true_return_sign": "UNKNOWN",
        "training": "STOP", "trading": "STOP", "new_account_years": 0,
    }
