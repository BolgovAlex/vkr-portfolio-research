"""Свод лимитов, смена статуса и сравнение с прежним NEXT."""

from collections import Counter
from fractions import Fraction

from inputs import BUDGETS, MODELS, STEPS
from limits import (
    CAUSES, GATES, PHASES, PREVIOUS_PHASES, deficit_extrema, guarantee_delta, phase_counts,
)


BORDERS = (("old", "before_rights", "EXECUTION"), ("before_rights", "trade", "RIGHTS"), ("trade", "close", "MARK"))
LIMIT_FIELDS = (
    "model", "budget", "steps", "admitted", "failed", "unguaranteed", "breach_before_rights",
    "breach_trade", "breach_close", "breach_admitted_before", "breach_admitted_close",
)


def rows_for(tape, model, budget):
    return [tape[(model, budget, step)] for step in STEPS]


def select_gates(rows):
    return [
        ("ALL_GATES", rows),
        *((gate, [row for row in rows if row["gate"] == gate]) for gate in GATES),
    ]


def breach_count(rows, phase, cause="union"):
    return sum(row["phases"][phase].breaches(cause) for row in rows)


def compact(model, budget, rows):
    gates = Counter(row["gate"] for row in rows)
    admitted = [row for row in rows if row["gate"] == "ADMITTED"]
    return dict(
        model=model, budget=budget, steps=len(rows), admitted=gates["ADMITTED"],
        failed=gates["SALE_FAILED"], unguaranteed=gates["NO_GUARANTEE"],
        breach_before_rights=breach_count(rows, "before_rights"),
        breach_trade=breach_count(rows, "trade"), breach_close=breach_count(rows, "close"),
        breach_admitted_before=breach_count(admitted, "before_rights"),
        breach_admitted_close=breach_count(admitted, "close"),
    )


def phase_tables(model, budget, rows, previous=False):
    names = PREVIOUS_PHASES if previous else PHASES
    by_gate = [("PREVIOUS", rows)] if previous else select_gates(rows)
    counts, maxima = [], []
    for phase in names:
        for gate, group in by_gate:
            phases = [(row["step"], row["phases"][phase]) for row in group]
            header = dict(model=model, budget=budget, phase=phase, gate=gate)
            counts.append(header | phase_counts(p for _, p in phases))
            for cause in CAUSES:
                maxima.append(dict(header, cause=cause, **deficit_extrema(phases, cause)))
    return counts, maxima


def transition_counts(rows, before, after):
    counts = dict(steps=len(rows))
    states = [(row["phases"][before], row["phases"][after]) for row in rows]
    for cause in CAUSES:
        flags = [(a.breaches(cause), b.breaches(cause)) for a, b in states]
        counts[f"entered_{cause}"] = sum(not left and right for left, right in flags)
        counts[f"cleared_{cause}"] = sum(left and not right for left, right in flags)
        counts[f"persisted_{cause}"] = sum(left and right for left, right in flags)
    return counts


def transitions(model, budget, rows):
    summary, events = [], []
    for before, after, label in BORDERS:
        for gate, group in select_gates(rows):
            summary.append(dict(
                model=model, budget=budget, boundary=label, gate=gate, **transition_counts(group, before, after),
            ))
        for row in rows:
            a, b = row["phases"][before], row["phases"][after]
            if a.category != b.category:
                events.append(dict(
                    model=model, budget=budget, step=row["step"], gate=row["gate"], boundary=label,
                    before_category=a.category, after_category=b.category,
                    old_nav_micro=a.nav, new_nav_micro=b.nav, old80=a.s80, old10=a.s10,
                    new80=b.s80, new10=b.s10, earned_micro=row["earned"], revaluation_micro=row["revaluation"],
                ))
    return summary, events


def certificates(model, budget, rows):
    eligible = [(row["step"], delta) for row in rows
                if (delta := guarantee_delta(row, row["phases"])) is not None]
    result = dict(model=model, budget=budget, compared=len(eligible), omitted=len(rows) - len(eligible))
    for index, cap in enumerate(("80", "10")):
        values = [(step, margin[index]) for step, margin in eligible]
        if values:
            min_step, minimum = min(values, key=lambda x: (x[1], x[0]))
            max_step, maximum = max(values, key=lambda x: (x[1], -x[0]))
        else:
            min_step = minimum = max_step = maximum = None
        result.update({
            f"equal{cap}": sum(value == 0 for _, value in values),
            f"min_delta{cap}": minimum, f"min_step{cap}": min_step,
            f"max_delta{cap}": maximum, f"max_step{cap}": max_step,
        })
    return result


def compare_previous(model, budget, rows, reference):
    out = []
    for phase in PHASES:
        for cause in CAUSES:
            known = phase in PREVIOUS_PHASES
            counts = dict(both=None, new_only=None, previous_only=None, neither=None)
            if known:
                flags = [(a["phases"][phase].breaches(cause), b["phases"][phase].breaches(cause))
                         for a, b in zip(rows, reference, strict=True)]
                totals = Counter(flags)
                counts = dict(
                    both=totals[True, True], new_only=totals[True, False],
                    previous_only=totals[False, True], neither=totals[False, False],
                )
            out.append(dict(
                model=model, budget=budget, phase=phase, cause=cause, status="OK" if known else "UNKNOWN",
                steps=len(rows) if known else None, **counts,
            ))
    return out


def _global_extreme(extrema, col):
    row = max(extrema, key=lambda r: r[col])
    return dict(model=row["model"], budget=row["budget"], phase=row["phase"], cause=row["cause"],
                step=row["usd_step" if col == "max_usd" else "bps_step"], value=row[col])


def summarize(ledger, counts, maxima, progress, certs):
    rows = list(ledger.values())
    totals = {
        g: {p: phase_counts(r["phases"][p] for r in rows if r["gate"] == g)
            for p in PHASES} for g in GATES
    }
    aggregate = {
        label: transition_counts(rows, before, after) for before, after, label in BORDERS
    }
    longest = {}
    new_rows = [r for r in maxima if r["gate"] == "ALL_GATES" and r["cause"] == "union"]
    for phase in PHASES:
        group = [r for r in new_rows if r["phase"] == phase]
        longest[phase] = max(group, key=lambda r: r["longest"])
    admitted_close = totals["ADMITTED"]["close"]["union"]
    admitted_n = totals["ADMITTED"]["close"]["steps"]
    return dict(
        cases=len(rows), by_gate=totals, transitions=aggregate, longest_union=longest,
        greatest_usd={c: _global_extreme([r for r in maxima if r["gate"] == "ALL_GATES" and r["cause"] == c],
                                        "max_usd") for c in ("80", "10")},
        greatest_bps={c: _global_extreme([r for r in maxima if r["gate"] == "ALL_GATES" and r["cause"] == c],
                                        "max_bps") for c in ("80", "10")},
        admitted_close_share=Fraction(admitted_close, admitted_n) if admitted_n else None,
        close_to_old_checked=len(MODELS) * len(BUDGETS) * (len(STEPS) - 1),
        close_to_old_equal=sum(
            ledger[(m, b, step)]["phases"]["close"] == ledger[(m, b, step + 1)]["phases"]["old"]
            for m in MODELS for b in BUDGETS for step in STEPS[:-1]
        ),
        rights_recovery_first=next((event for event in progress if event["boundary"] == "RIGHTS"
                                    and event["after_category"] == "pass"), None),
        revaluation_entered_admitted=transition_counts([r for r in rows if r["gate"] == "ADMITTED"],
                                                       "trade", "close")["entered_union"],
        guarantee=dict(
            checked=sum(r["compared"] for r in certs), omitted=sum(r["omitted"] for r in certs),
            min80=min(r["min_delta80"] for r in certs if r["min_delta80"] is not None),
            min10=min(r["min_delta10"] for r in certs if r["min_delta10"] is not None),
            equal80=sum(r["equal80"] for r in certs), equal10=sum(r["equal10"] for r in certs),
        ),
        previous={m: {
            phase: next(row["union"] for row in counts if row["model"] == m and row["budget"] == "PREVIOUS"
                        and row["phase"] == phase)
            for phase in PREVIOUS_PHASES
        } for m in MODELS},
        previous_before_rights="UNKNOWN",
    )


def analyze(ledger, previous):
    compact_rows, counts, maxima, transition_rows, events, certs, comparisons = [], [], [], [], [], [], []
    for model in MODELS:
        past = rows_for(previous, model, "PREVIOUS")
        phase_count, extrema = phase_tables(model, "PREVIOUS", past, True)
        counts.extend(phase_count)
        maxima.extend(extrema)
        for budget in BUDGETS:
            rows = rows_for(ledger, model, budget)
            compact_rows.append(compact(model, budget, rows))
            phase_count, extrema = phase_tables(model, budget, rows)
            counts.extend(phase_count)
            maxima.extend(extrema)
            groups, change = transitions(model, budget, rows)
            transition_rows.extend(groups)
            events.extend(change)
            certs.append(certificates(model, budget, rows))
            comparisons.extend(compare_previous(model, budget, rows, past))
    result = summarize(ledger, counts, maxima, events, certs)
    tables = dict(
        limits=compact_rows, phase_counts=counts, extrema=maxima, transitions=transition_rows,
        phase_events=events, guarantees=certs, versus_previous=comparisons,
    )
    return tables, result
