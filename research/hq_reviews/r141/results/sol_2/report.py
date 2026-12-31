"""Общий хвост, календарные фазы и идеализированная точность"""

from itertools import permutations

from r141 import feed
from r141.results.sol_2 import study
from r141.results.sol_2.release import Release, small_difference, subtract, support


TABLES = ("risk", "calendar", "phase_counts", "pairs", "phase_pairs")
BOOK_ORDER = ("H", "M", "B", "E")


def pct(value):
    return round(100 * value, 6)


def signs(rows, column):
    sizes = {k.lower(): sum(r[column] == k for r in rows) for k in ("NEGATIVE", "ZERO", "POSITIVE")}
    return dict(**sizes, sign_change=bool(sizes["negative"] and sizes["positive"]))


def pairs_data(loss, own, paired, release, readable, phases):
    published_own_differences = [subtract(own[a].terms, own[b].terms) for a, b in permutations(
        (name for name in BOOK_ORDER if name in readable), 2
    )]
    for a, b in feed.PAIRS:
        common = paired[a, b]
        diff = own[a].average - own[b].average
        terms = subtract(own[a].terms, own[b].terms)
        own_safe = a in readable and b in readable and support(terms) >= 5 and not small_difference(terms)
        paired_safe = release.allow(common, published_own_differences)
        pair_phases = [r for r in phases if (r["candidate"], r["control"]) == (a, b)]
        yield dict(
            candidate=a, control=b, windows=len(loss[b]), own_nonzero=support(terms),
            paired_nonzero=support(common.terms),
            own_pp=pct(diff) if own_safe else None, own_status="OK" if own_safe else "WITHHELD",
            paired_pp=pct(common.average) if paired_safe else None, paired_status="OK" if paired_safe else "WITHHELD",
            own_sign=study.sign(diff), paired_sign=study.sign(common.average),
            own_phase_signs=signs(pair_phases, "own_sign"), paired_phase_signs=signs(pair_phases, "paired_sign"),
        )


def build(panel):
    checks = study.validate(panel)
    scope = panel["scope"]
    loss = {name: panel["books"][name]["loss"] for name in feed.BOOKS}
    own, paired = study.tails(loss)
    release = Release(feed.BOOKS)
    readable = {k for k in BOOK_ORDER if release.allow(own[k])}
    risk = [dict(book=k, **study.metrics(x), tail_observations=len(own[k].selected),
                 tail_nonzero=support(own[k].terms), es_percent=pct(own[k].average) if k in readable else None,
                 es_status="OK" if k in readable else "WITHHELD") for k, x in loss.items()]
    phase_counts = []
    phase_pairs = []
    for counts, comparisons in study.phase_rows(loss):
        phase_counts.extend(counts)
        phase_pairs.extend(comparisons)
    calendar = [{k: v for k, v in r.items() if k != "phase"} for r in phase_counts if r["phase"] == 0]
    pairs = list(pairs_data(loss, own, paired, release, readable, phase_pairs))
    main = pairs[0]
    return dict(
        scope=scope, status="OK_CONDITIONAL", stop=None, execution="STOP", annual_policy_risk="UNKNOWN",
        independent_validation="UNKNOWN", capital_ratio_checks=checks,
        experiment=dict(panel_reads=1, new_trading_paths=0, conditional_fee_bps_per_side=3),
        primary=dict(comparison="H/M", own_sign=main["own_sign"], paired_sign=main["paired_sign"],
                     own_phase_changes_sign=main["own_phase_signs"]["sign_change"],
                     paired_phase_changes_sign=main["paired_phase_signs"]["sign_change"]),
        risk=risk, calendar=calendar, phase_counts=phase_counts, pairs=pairs, phase_pairs=phase_pairs,
        independent_zero_exceedances=study.ideal_bound(scope["calendar"]),
    )


def stopped(reason, scope):
    return dict(scope=scope, status="STOP", stop=reason, execution="STOP", annual_policy_risk="UNKNOWN",
                independent_validation="UNKNOWN", capital_ratio_checks=0, primary={"status": "UNKNOWN"},
                **{name: [] for name in TABLES})
