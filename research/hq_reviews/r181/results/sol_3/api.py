"""Покрытие общего календаря сведениями о правах R133"""

from r181 import feed

SLICE_FLAGS = {
    "amount_or_term": "slices_unknown_amount_or_term",
    "path_gap": "slices_with_unresolved_path",
    "pending": "slices_pending_to_close",
}

DETAIL_FIELDS = {
    "unknown_amount": "slices_unknown_amount",
    "unknown_term": "slices_unknown_term",
    "right_censored": "shared_censored",
    "without_visible_records": "without_records_visible",
}


def rights(r, g):
    """Проверить общую сессию и видимые пробелы по результатам перехода"""
    feed.require(g in feed.GROUPS, "Группа сравнения")
    facts = [r["after"][book]["rights"] for book in g]
    if any(values is None for values in facts):
        return dict(covered=False, observed=None, clear=None, **dict.fromkeys(SLICE_FLAGS))

    sessions = {values["shared_session"] for values in facts}
    observed = len(sessions) == 1 and None not in sessions
    indicators = {}
    for key, field in SLICE_FLAGS.items():
        flags = [values.get(field) for values in facts]
        feed.require(all(type(flag) is int and flag in (0, 1) for flag in flags), "Признак прав")
        indicators[key] = any(flags)

    return dict(
        covered=True,
        observed=observed,
        clear=observed and not indicators["amount_or_term"] and not indicators["path_gap"],
        **indicators,
    )


def _profile(rows, days, denominator, **details):
    profile = feed.profile(rows, days)
    share = [profile["count"], denominator] if denominator else None
    return dict(profile, share=share, **details)


def _stages(rows, base, conditions, denominator):
    stages = {"covered": _profile(rows, base, denominator, lost=denominator - len(base))}
    remaining = base
    for step, eligible in conditions.items():
        selected = remaining & eligible
        stages[step] = _profile(rows, selected, denominator, lost=len(remaining - selected))
        remaining = selected
    return stages


def _group(rows, scope, group):
    states = {row["day"]: rights(row, group) for row in rows}
    covered = {day for day, state in states.items() if state["covered"]}
    feed.require(covered == {row["day"] for row in scope}, "Охват группы")
    denominator = len(covered)

    conditions = {
        "observed": {day for day in covered if states[day]["observed"]},
        "known_amount_and_term": {day for day in covered if not states[day]["amount_or_term"]},
        "clear_path": {day for day in covered if not states[day]["path_gap"]},
    }
    clear = {day for day in covered if states[day]["clear"]}
    pending = {day for day in covered if states[day]["pending"]}
    diagnostics = {
        key: {
            row["day"] for row in scope
            if any(row["after"][book]["rights"][field] == 1 for book in group)
        }
        for key, field in DETAIL_FIELDS.items()
    }
    diagnostics.update(
        amount_or_term=covered - conditions["known_amount_and_term"],
        path_gap=covered - conditions["clear_path"],
        pending=pending,
        without_visible_records_in_clear=clear & diagnostics["without_visible_records"],
    )
    diagnostics["amount_or_term_and_path_gap"] = diagnostics["amount_or_term"] & diagnostics["path_gap"]
    strict_in = {
        row["day"] for row in scope
        if all(row["signal"]["books"][book]["prior"] == "STRICT" for book in group)
    }
    strict_out = {
        row["day"] for row in scope
        if all(row["after"][book]["phase"] == "STRICT" for book in group)
    }

    leave_one_out = {}
    for omitted in conditions:
        kept = covered.intersection(*(days for step, days in conditions.items() if step != omitted))
        leave_one_out[omitted] = _profile(rows, kept, denominator, regained=len(kept - clear))

    return dict(
        denominator_signals=denominator,
        stages=_stages(rows, covered, conditions, denominator),
        strict_in=_stages(rows, strict_in, conditions, denominator),
        strict_out=_stages(rows, strict_out, conditions, denominator),
        first_dependent=_profile(rows, strict_in - strict_out, denominator),
        first_dependent_clear=_profile(rows, clear & (strict_in - strict_out), denominator),
        leave_one_out=leave_one_out,
        diagnostics={
            key: _profile(rows, days, denominator) for key, days in diagnostics.items()
        },
        clear_without_pending=_profile(rows, clear - pending, denominator, lost=len(clear & pending)),
    )


def _example(scope):
    for row in scope:
        if rights(row, feed.BOOKS)["clear"]:
            for book in feed.BOOKS:
                facts = row["after"][book]["rights"]
                if (
                    facts["close_records"] == facts["close_pending"]
                    == facts["close_amount_known"] == facts["close_term_known"] == 1
                ):
                    return dict(
                        status="PENDING", book=book, day=row["day"], end=row["end"],
                        shared_session=facts["shared_session"],
                        close_pending=1, close_amount_known=1, close_term_known=1,
                        actual_payment="UNKNOWN", spendable="UNKNOWN",
                    )
    return dict(status="UNKNOWN", reason="NO_OBSERVED_KNOWN_TERM_EXAMPLE")


def study():
    """Потери общих дат и отдельные счетчики срезов каждой книги"""
    rows = feed.cases()
    scope = [row for row in rows if row["nominal"]]
    groups = {group: _group(rows, scope, group) for group in feed.GROUPS}

    books = {}
    for book in feed.BOOKS:
        facts = [row["after"][book]["rights"] for row in scope]
        books[book] = dict(
            covered_slices=len(facts),
            flat_in_slices=sum(row["signal"]["books"][book]["prior"] == "FLAT" for row in scope),
            flat_out_slices=sum(row["after"][book]["phase"] == "FLAT" for row in scope),
            **{
                key + "_slices": sum(values[field] == 1 for values in facts)
                for key, field in (SLICE_FLAGS | DETAIL_FIELDS).items()
            },
        )

    edge = scope[-1] if scope else None
    right_edge = None if edge is None else dict(
        day=edge["day"], end=edge["end"],
        books={
            book: {
                key: edge["after"][book]["rights"][key]
                for key in ("shared_session", "shared_records", "shared_censored",
                            "close_pending", "close_term_after_window", "slices_with_unresolved_path")
            }
            for book in feed.BOOKS
        },
    )
    return dict(
        calendar_signals=len(rows),
        covered_signals=len(scope),
        outside_signals=len(rows) - len(scope),
        book_slices=sum(book["covered_slices"] for book in books.values()),
        flat_in_slices=sum(book["flat_in_slices"] for book in books.values()),
        flat_out_slices=sum(book["flat_out_slices"] for book in books.values()),
        groups=groups,
        books=books,
        right_edge=right_edge,
        waiting_example=_example(scope),
    )
