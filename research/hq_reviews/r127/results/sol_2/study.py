"""Потоковая сверка назначения, пути и двух якорей S04"""

from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction

from api import daily, nominal
from query import INCLUDE, feed, grid, group_rows, query


def anchor_rows(anchor, days, left, right, path_checks):
    """Сгруппировать результаты одного якоря по дате и выпуску"""
    by_day = {day: {} for day in days}
    for issue in left.keys() | right.keys():
        records = left.get(issue, []) + right.get(issue, [])
        indexed = {(row["date"], row["kind"]): row for row in records}
        statuses = daily(anchor, issue, days, records)
        path_checks["groups"] += 1
        if (days[0], "entry") in indexed:
            path_checks["assigned"] += 1
        else:
            path_checks["without_assignment"] += 1
        if all((day, "path") in indexed for day in days):
            path_checks["complete_dates"] += 1
        else:
            path_checks["incomplete_dates"] += 1
        if (days[-1], "path") not in indexed:
            path_checks["missing_right_edge"] += 1
        for day, status in statuses.items():
            entry = indexed.get((day, "entry"))
            path = indexed.get((day, "path"))
            by_day[day][issue] = {
                "entry": entry is not None, "path": path is not None,
                "assignment_price": None if entry is None else nominal(entry)[0],
                "price": status["price"], "reason": status["reason"],
                "unit_unchanged": path is not None and path["factor"] == 1 and path["basis_failure"] is False,
            }
    return by_day


def compare_boundary(old, new):
    """Сравнить пригодные записанные номиналы, отдельно от совместимости баз"""
    if old["price"] is None or new["price"] is None:
        return "NONCOMPARABLE", None
    left, right = (Fraction(Decimal(str(side["price"]))) for side in (old, new))
    delta = abs(right - left)
    if delta == 0:
        return "EQUAL", None
    return "DIFFERENT", (delta, delta / left)


def has_row(slot):
    return slot["entry"] or slot["path"]


def session_row(day, old, new, supplied, counts, differences):
    """Свернуть два набора к уникальному выпуску на дату, сохранив счетчики якорей"""
    slots = [*old.values(), *new.values()]
    known = {issue for group in (old, new) for issue, item in group.items() if item["price"] is not None}
    assigned = {issue for group in (old, new) for issue, item in group.items() if item["assignment_price"] is not None}
    counts.update(item["reason"] for item in slots)
    boundary = Counter()
    changed = []
    for issue in sorted(old.keys() & new.keys()):
        previous, current = old[issue], new[issue]
        if not (has_row(previous) and has_row(current)):
            continue
        category, delta = compare_boundary(previous, current)
        boundary["overlap"] += 1
        boundary[category] += 1
        if delta is not None:
            differences.append(delta)
            changed.append(issue)
        if previous["price"] is not None and current["price"] is None:
            boundary["old_only"] += 1
        if previous["price"] is None and current["price"] is not None:
            boundary["new_only"] += 1

    old_observed = {issue for issue, item in old.items() if has_row(item)}
    new_observed = {issue for issue, item in new.items() if has_row(item)}
    if old_observed and new_observed:
        boundary["known_old_without_new"] = sum(old[issue]["price"] is not None for issue in old_observed - new_observed)
        boundary["known_new_without_old"] = sum(new[issue]["price"] is not None for issue in new_observed - old_observed)

    entries = sum(item["entry"] for item in slots)
    paths = sum(item["path"] for item in slots)
    if known:
        coverage = "CONDITIONAL_ONLY"
    elif not supplied:
        coverage = "NO_S04_SUPPLY"
    elif not entries and not paths:
        coverage = "LOCAL_NO_ROWS"
    else:
        coverage = "LOCAL_NO_PRICE"
    return {
        "day": day, "coverage": coverage, "entry_records": entries, "path_records": paths,
        "assignment_issue_days": len(assigned), "daily_issue_days": len(known),
        "daily_anchor_issue_days": sum(item["price"] is not None for item in slots),
        "added_issue_days": len(known - assigned), "lost_issue_days": len(assigned - known),
        "boundary_two_anchors": boundary["overlap"], "boundary_equal": boundary["EQUAL"],
        "boundary_different": boundary["DIFFERENT"], "boundary_noncomparable": boundary["NONCOMPARABLE"],
        "overwrite_removes_known": boundary["old_only"], "overwrite_adds_unsupported": boundary["new_only"],
        "known_old_without_new_row": boundary["known_old_without_new"],
        "known_new_without_old_row": boundary["known_new_without_old"],
    }, changed


def read_months(root, windows):
    closes = [end for end, _ in windows.values()]
    frames = feed.frames(feed.END, root, include=INCLUDE, first=closes[0])
    for (anchor, (end, days)), frame in zip(windows.items(), frames, strict=True):
        expected = days if end == feed.END else days[:-1]
        if frame["day"] != end or frame["start"] != anchor or frame["span"][1:] != expected:
            raise ValueError(f"Фактические сессии блока расходятся с календарем {end}")
        yield group_rows(frame, windows)


def select_example(older, today_old, today_new, candidates):
    """Первое расхождение, перед которым подтверждена условная одна старая акция"""
    for issue in candidates:
        before = older.get(issue)
        if before is not None and before["price"] is not None and before["unit_unchanged"] and today_old[issue]["unit_unchanged"]:
            return issue, before, today_old[issue], today_new[issue]
    return None


def strict_time_control():
    cutoff = datetime(2021, 12, 31, 16, 0, tzinfo=timezone.utc)
    before = cutoff.replace(hour=15, minute=59)
    after = cutoff.replace(minute=1)
    return {
        "timely": feed.available(cutoff, before, before),
        "late_status": feed.available(cutoff, after, before),
        "late_version": feed.available(cutoff, before, after),
        "no_received_time": feed.available(cutoff, None, before),
    }


def calculate(root):
    windows = grid()
    month_groups = iter(read_months(root, windows))
    current = next(month_groups)
    previous_right, previous_before_right = {}, {}
    previous_anchor, previous_close = None, None
    rows = []
    path_checks, reasons = Counter(), Counter()
    differences = []
    example = None
    for anchor, (end, days) in windows.items():
        if current is None:
            raise ValueError(f"Отсутствует месячный блок {end}")
        following = next(month_groups, None)
        left = current.get(anchor, {})
        right = following.get(anchor, {}) if following is not None else {}
        by_day = anchor_rows(anchor, days, left, right, path_checks)
        active = days if end == feed.END else days[:-1]
        for day in active:
            old = previous_right if day == active[0] else {}
            row, differing_keys = session_row(day, old, by_day[day], bool(current), reasons, differences)
            rows.append(row)
            if example is None and differing_keys:
                candidate = select_example(previous_before_right, old, by_day[day], differing_keys)
                if candidate is not None:
                    issue, before, old_edge, new_edge = candidate
                    example = (issue, previous_anchor, anchor, previous_close, day, before, old_edge, new_edge)
        previous_anchor, previous_close = anchor, end
        previous_right = by_day[days[-1]]
        previous_before_right = by_day[days[-2]]
        current = following

    expected = [day for day in feed.sessions(feed.END) if day > feed.FIRST]
    if len(windows) != 300 or len(expected) != 6293 or [row["day"] for row in rows] != expected:
        raise ValueError("Шкала владения должна включать все 6293 сессии без дублей")
    public_example = {"status": "UNKNOWN", "reason": "NO_COMPARABLE_EXAMPLE"}
    if example is not None:
        issue, older, newer, before_day, boundary_day, before, old_quote, new_quote = example
        for owner, expected_status in ((older, old_quote), (newer, new_quote)):
            limited = query(root, owner, issue, boundary_day)
            if (limited["price"], limited["reason"], limited["overlap"]) != (
                expected_status["price"], expected_status["reason"], True,
            ):
                raise ValueError("Запрос на границе расходится после отсечения будущих блоков")
        public_example = {
            "previous_anchor": older, "next_anchor": newer, "last_close_before_boundary": before_day,
            "shared_session": boundary_day, "previous_close_status": before["reason"],
            "previous_anchor_status": old_quote["reason"], "next_anchor_status": new_quote["reason"],
            "recorded_numbers": "DIFFERENT", "common_share_basis": "UNKNOWN",
            "transfer_one_share": "STOP", "prefix_check": "OK",
        }
    return {
        "rows": rows, "path_checks": path_checks, "reasons": reasons, "differences": differences,
        "example": public_example, "strict_time_control": strict_time_control(),
    }
