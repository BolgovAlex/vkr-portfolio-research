"""Охват исходов широкой архивной выборки US-1997-2021"""

from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import groupby

from r183 import feed


_GROUPS = ("broad", "p60", "complement")
_COUNTS = ("eligible", "strict", "added", "unresolved")


def breadth(r):
    """Связать ширину на сигнале с двумя правилами оценки следующего исхода"""
    signal, after = r["signal"], r["after"]
    broad, p60 = signal["broad"], signal["p60"]
    strict, quoted, strict60, quoted60 = (after[key] for key in ("strict", "quoted", "strict60", "quoted60"))
    feed.require(
        all(type(n) is int for n in (broad, p60, strict, quoted, strict60, quoted60))
        and 0 <= p60 <= broad
        and 0 <= strict <= quoted <= broad
        and 0 <= strict60 <= quoted60 <= p60,
        "Счетчики широкой выборки",
    )
    added, added60 = quoted - strict, quoted60 - strict60
    unresolved, unresolved60 = broad - quoted, p60 - quoted60
    feed.require(
        strict60 <= strict and added60 <= added and unresolved60 <= unresolved,
        "Вложенность предыстории по трем исходам",
    )
    return dict(
        broad=broad, p60=p60, strict=strict, quoted=quoted, strict60=strict60, quoted60=quoted60,
        added=added, added60=added60, unresolved=unresolved, unresolved60=unresolved60,
    )


def _cohorts(row):
    broad = dict(eligible=row["broad"], strict=row["strict"], added=row["added"], unresolved=row["unresolved"])
    p60 = dict(eligible=row["p60"], strict=row["strict60"], added=row["added60"], unresolved=row["unresolved60"])
    complement = {k: broad[k] - p60[k] for k in _COUNTS}
    return dict(broad=broad, p60=p60, complement=complement)


def _pct(n, d):
    return Fraction(100 * n, d) if d else None


def _fmt(q):
    if q is None:
        return None
    with localcontext() as ctx:
        ctx.prec = 60
        return f"{Decimal(q.numerator) / Decimal(q.denominator):.8f}"


def _mean(values):
    defined = [x for x in values if x is not None]
    return sum(defined) / len(defined) if defined else None


def _rates(counts):
    n, strict, added, unresolved = (counts[k] for k in _COUNTS)
    gaps = added + unresolved
    return dict(
        strict=_pct(strict, n), quoted=_pct(strict + added, n), added=_pct(added, n),
        strict_missing=_pct(gaps, n), unresolved=_pct(unresolved, n),
        recovered_strict_gaps=_pct(added, gaps),
    )


def _statuses(counts):
    if counts["eligible"] == 0:
        return dict(coverage_status="NO_DENOMINATOR", recovery_status="NO_DENOMINATOR")
    recovery = "NO_STRICT_GAPS" if counts["eligible"] == counts["strict"] else "OK"
    return dict(coverage_status="OK", recovery_status=recovery)


def _group_summary(counts):
    total = {k: sum(c[k] for c in counts) for k in _COUNTS}
    pooled = _rates(total)
    monthly = [_rates(c) for c in counts]
    return dict(
        counts={**total, "quoted": total["strict"] + total["added"]},
        row_pct={k: _fmt(v) for k, v in pooled.items()},
        mean_monthly_pct={k: _fmt(_mean(m[k] for m in monthly)) for k in pooled},
        months_with_denominator=sum(c["eligible"] > 0 for c in counts),
        months_with_strict_gaps=sum(c["added"] + c["unresolved"] > 0 for c in counts),
        fully_strict_months=sum(c["eligible"] > 0 and c["strict"] == c["eligible"] for c in counts),
        fully_quoted_months=sum(c["eligible"] > 0 and c["unresolved"] == 0 for c in counts),
        **_statuses(total),
    )


def _period_summary(monthly):
    groups = {g: _group_summary([row["groups"][g] for row in monthly]) for g in _GROUPS}
    signal_members = groups["broad"]["counts"]["eligible"]
    excluded = groups["complement"]["counts"]["eligible"]
    mean_loss = _mean(
        _pct(row["groups"]["complement"]["eligible"], row["groups"]["broad"]["eligible"])
        for row in monthly
    )
    return dict(
        months=len(monthly), groups=groups,
        prehistory=dict(
            eligible=groups["p60"]["counts"]["eligible"], excluded=excluded,
            excluded_row_pct=_fmt(_pct(excluded, signal_members)),
            excluded_mean_monthly_pct=_fmt(mean_loss),
            status="OK" if signal_members else "NO_DENOMINATOR",
        ),
    )


def _compare(monthly, pooled, reference, metric):
    differences = []
    for row in monthly:
        a = _rates(row["groups"]["p60"])[metric]
        b = _rates(row["groups"][reference])[metric]
        if a is not None and b is not None:
            differences.append(a - b)
    full_a = _rates(pooled["groups"]["p60"]["counts"])[metric]
    full_b = _rates(pooled["groups"][reference]["counts"])[metric]
    return dict(
        row_pp=_fmt(full_a - full_b if full_a is not None and full_b is not None else None),
        mean_monthly_pp=_fmt(_mean(differences)), comparable_months=len(differences),
        higher=sum(d > 0 for d in differences), same=sum(d == 0 for d in differences),
        lower=sum(d < 0 for d in differences),
    )


def _extremes(points):
    defined = [(year, value) for year, value in points if value is not None]
    if not defined:
        return dict(minimum=None, maximum=None)
    first = min(defined, key=lambda p: (p[1], p[0]))
    last = min(defined, key=lambda p: (-p[1], p[0]))
    return dict(
        minimum=dict(year=first[0], pct=_fmt(first[1])),
        maximum=dict(year=last[0], pct=_fmt(last[1])),
    )


def _year_extremes(annual):
    return {
        g: {
            metric: _extremes(
                (r["year"], _rates(r["groups"][g]["counts"])[metric]) for r in annual
            )
            for metric in ("strict_missing", "unresolved", "added")
        }
        for g in _GROUPS
    }


def study():
    """Подготовить раздельные карты широкой выборки и календарь индекса"""
    rows = feed.cases()
    monthly = [
        dict(day=r["signal"]["day"], end=r["after"]["end"], groups=_cohorts(breadth(r)))
        for r in rows
    ]
    overall = _period_summary(monthly)
    annual = [
        dict(year=int(year), **_period_summary(list(items)))
        for year, items in groupby(monthly, key=lambda r: r["end"][:4])
    ]
    comparison = {
        g: {k: _compare(monthly, overall, g, k) for k in ("strict_missing", "unresolved")}
        for g in ("broad", "complement")
    }
    return dict(
        version=feed.VERSION, overall=overall, annual=annual, annual_extremes=_year_extremes(annual),
        p60_minus=comparison,
        monthly=[
            dict(day=r["day"], end=r["end"], groups={
                g: dict(c, **_statuses(c)) for g, c in r["groups"].items()
            })
            for r in monthly
        ],
        index_calendar=dict(
            ready_signals=sum(r["signal"]["ready"] for r in rows),
            strict_closings=sum(r["after"]["strict_out"] for r in rows),
            first_conditional_close=next((r["after"]["end"] for r in rows if not r["after"]["strict_out"]), None),
            exits_between_signal_and_close=sum(r["after"]["exits"] for r in rows),
        ),
    )
