"""Доминирование первого порядка и сравнение по общей дате начала."""

from datetime import date
from fractions import Fraction as F

from r197 import feed


def _unknown(reason, n):
    return {
        "status": "UNKNOWN", "reason": reason, "n": n,
        "first": None, "paired": None, "first_supplement": None, "paired_supplement": None,
        "rank": None, "start": None, "wins": None, "ties": None, "losses": None,
    }


def _validate(group, a, b):
    feed.require(a in feed.BOOKS and b in feed.BOOKS and a != b, "направление")
    if group is None:
        return "MISSING_GROUP"
    feed.require(isinstance(group, tuple), "группа")
    if not group:
        return "EMPTY_GROUP"
    feed.require(all(isinstance(row, feed.Outcome) for row in group), "строка")
    years = group[0].years
    feed.require(type(years) is int and years > 0, "срок")
    previous = None
    missing = False
    for row in group:
        feed.require(type(row.years) is int and row.years == years, "срок")
        feed.require(type(row.ready) is int and 0 <= row.ready <= 12 * years, "допуск")
        try:
            start, end = date.fromisoformat(row.start), date.fromisoformat(row.end)
        except (TypeError, ValueError):
            raise ValueError("STOP даты") from None
        feed.require(
            (row.start, row.end) == (start.isoformat(), end.isoformat())
            and end.year - start.year == years
            and (previous is None or (start > previous[0] and end > previous[1])),
            "даты",
        )
        previous = start, end
        feed.require(isinstance(row.value, dict), "капитал")
        for book in (a, b):
            value = row.value.get(book)
            if value is None:
                missing = True
            else:
                feed.require(type(value) is F and value > 0, "капитал")
    return "MISSING_VALUE" if missing else None


def _cents(value):
    return (100 * value.numerator + value.denominator - 1) // value.denominator


def _on_date(row, a, b):
    return {
        "start": row.start, "end": row.end,
        "a_usd": feed.ratio(row.value[a]), "b_usd": feed.ratio(row.value[b]),
        "a_minus_b_usd": feed.ratio(row.value[a] - row.value[b]),
    }


def order(group, a, b):
    """Вернуть точные добавки для двух слабых отношений порядка."""
    reason = _validate(group, a, b)
    if reason is not None:
        return _unknown(reason, len(group) if group is not None else None)

    left = sorted(group, key=lambda row: (row.value[a], row.start))
    right = sorted(group, key=lambda row: (row.value[b], row.start))
    by_rank = [y.value[b] - x.value[a] for x, y in zip(left, right)]
    by_start = [row.value[b] - row.value[a] for row in group]
    rank = max(range(len(group)), key=by_rank.__getitem__)
    index = max(range(len(group)), key=by_start.__getitem__)
    impact_rank = by_rank[rank]
    impact_paired = by_start[index]
    first = max(F(0), impact_rank)
    paired = max(F(0), impact_paired)

    same_date = group[index]
    rank_a = next(k for k, row in enumerate(left) if row.start == same_date.start)
    rank_b = next(k for k, row in enumerate(right) if row.start == same_date.start)
    partner_b = right[rank_a]
    partner_a = left[rank_b]
    return {
        "status": "PASS",
        "n": len(group),
        "first": impact_rank <= 0,
        "paired": impact_paired <= 0,
        "first_supplement": feed.ratio(first),
        "paired_supplement": feed.ratio(paired),
        "first_supplement_cents": feed.ratio(_cents(first)),
        "paired_supplement_cents": feed.ratio(_cents(paired)),
        "supplement_gap": feed.ratio(paired - first),
        "rank": rank + 1,
        "start": same_date.start,
        "wins": sum(d < 0 for d in by_start),
        "ties": sum(d == 0 for d in by_start),
        "losses": sum(d > 0 for d in by_start),
        "equal_distributions": all(d == 0 for d in by_rank),
        "rank_reassignments": sum(x.start != y.start for x, y in zip(left, right)),
        "rank_ties": sum(d == 0 for d in by_rank),
        "idle_ties": sum(row.ready == 0 and d == 0 for row, d in zip(group, by_start)),
        "paired_losses_at_first_supplement": sum(d > first for d in by_start),
        "rank_witness": {
            "a_date": _on_date(left[rank], a, b),
            "b_date": _on_date(right[rank], a, b),
            "b_minus_a_usd": feed.ratio(impact_rank),
        },
        "paired_witness": {
            **_on_date(same_date, a, b),
            "rank_a": rank_a + 1,
            "rank_b": rank_b + 1,
            "b_partner_start": partner_b.start,
            "b_partner_usd": feed.ratio(partner_b.value[b]),
            "a_partner_start": partner_a.start,
            "a_partner_usd": feed.ratio(partner_a.value[a]),
        },
    }


def study():
    cases = {key: order(group, a, b) for key, group, a, b in feed.cases()}
    found = {key: row for key, row in cases.items() if row["status"] == "PASS"}
    maximum = max((F(row["supplement_gap"]) for row in found.values()), default=None)
    return {
        "cases": cases,
        "summary": {
            "primary": "B-H/1",
            "computed": len(found),
            "first_holds": sum(row["first"] for row in found.values()),
            "paired_holds": sum(row["paired"] for row in found.values()),
            "first_only": [key for key, row in found.items() if row["first"] and not row["paired"]],
            "positive_supplement_gap": sum(F(row["supplement_gap"]) > 0 for row in found.values()),
            "largest_supplement_gap": feed.ratio(maximum) if maximum is not None else None,
            "largest_gap_cases": [key for key, row in found.items() if F(row["supplement_gap"]) == maximum],
        },
    }
