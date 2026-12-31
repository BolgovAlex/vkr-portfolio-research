"""Дневные границы S04 и цепочки переноса на календаре R128"""

import sys
from collections import Counter
from pathlib import Path

from api import _carry, carry


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r127.results.sol_2.api import daily
from r127.results.sol_3.api import units
from r128 import feed


INCLUDE = ("nominal", "actions")
RAW_CONTROL = {"raw_equal": 30593, "raw_different": 158, "raw_unknown": 18}


def calendar():
    months, sessions = feed.dates(), feed.sessions()
    months = months[months.index(feed.FIRST):]
    pos = {day: index for index, day in enumerate(sessions)}
    result = []
    for old, new, release in zip(months[:-1], months[1:], [*months[2:], feed.END], strict=True):
        lo, hi = pos[old] + 1, min(pos[new] + 2, len(sessions))
        result.append((old, new, sessions[lo:hi], release))
    covered = [day for _, new, days, _ in result for day in (days if new == feed.END else days[:-1])]
    if covered != sessions[pos[feed.FIRST] + 1:] or len(covered) != 6293:
        raise ValueError("Шкала владения содержит разрыв или повтор")
    return result


def _frame_index(frame, grid, *, through=None):
    """Отобрать даты до чтения остальных полей среза"""
    if not frame["span"] or frame["span"][0] != frame["start"] or frame["span"][-1] != frame["day"]:
        raise ValueError(f"Границы среза расходятся на {frame['day']}")
    sessions = set(frame["span"][1:])
    nominal, actions = {}, []
    for row in frame["nominal"]:
        day = row["date"]
        if through is not None and day > through:
            continue
        anchor = row["anchor"]
        if day not in sessions or day not in grid.get(anchor, ()):
            raise ValueError(f"Номинал вне сессий блока или окна якоря {day}")
        nominal.setdefault(anchor, {}).setdefault(row["security_id"], []).append(row)
    for row in frame["actions"]:
        day = row["day"]
        if through is not None and day > through:
            continue
        if not frame["start"] < day <= frame["day"]:
            raise ValueError(f"Событие вне месяца {day}")
        actions.append(row)
    return nominal, actions


def _at_boundary(old, new, days, left, right, grid):
    day = days[-1]
    if left["day"] != new or left["start"] != old or left["span"][1:] != (days if right is None else days[:-1]):
        raise ValueError(f"Сессии пути расходятся с календарем {old}")
    earlier, actions = _frame_index(left, grid)
    later, events = {}, []
    if right is not None:
        expected = grid[new] if right["day"] == feed.END else grid[new][:-1]
        if right["start"] != new or right["span"][1:] != expected or not expected or expected[0] != day:
            raise ValueError(f"Неверная общая сессия {new}")
        later, events = _frame_index(right, grid, through=day)
    old_left, old_edge, new_edge = earlier.get(old, {}), later.get(old, {}), later.get(new, {})
    return old_left, old_edge, new_edge, actions + events


def _raw_category(left, right):
    if left is None or right is None:
        return "raw_unknown"
    return "raw_equal" if left == right else "raw_different"


class Chains:
    """Максимальные последовательности принятых стыков по выпуску"""

    def __init__(self):
        self.open = {}
        self.finished = {}

    def add(self, old, new, accepted):
        for issue in self.open.keys() - accepted.keys():
            self._close(issue)
        for issue, changed in accepted.items():
            first, last, steps, touched = self.open.get(issue, (old, old, 0, False))
            if last != old:
                raise ValueError("Разрыв в календаре открытой цепочки")
            self.open[issue] = first, new, steps + 1, touched or changed

    def _close(self, issue):
        first, last, steps, touched = self.open.pop(issue)
        self.finished[issue, first, last] = steps, touched

    def finish(self):
        for issue in list(self.open):
            self._close(issue)
        return self.finished


def evaluate(old, new, security_id, days, older, newer, actions):
    """Исполнить общий вызов и сохранить отказ при неполном календаре"""
    expected = set(days)
    present = {row["date"] for row in older if row["kind"] == "path"}
    if any(row["date"] not in expected for row in older):
        raise ValueError(f"Сессия выходит за календарь старого якоря {old}")
    if older and present != expected:
        return _carry(old, new, security_id, days[-1], older + newer, actions, old_days=days)
    return carry(old, new, security_id, days[-1], older + newer, actions)


def _boundary_rows(old, new, days, inputs, decomposition, differences, example):
    older, edge, newer, actions = inputs
    day = days[-1]
    tally = Counter()
    accepted = {"quantity": {}, "value": {}, "overwrite": {}}
    for issue in sorted(older.keys() | edge.keys() | newer.keys()):
        old_rows = older.get(issue, []) + edge.get(issue, [])
        new_rows = newer.get(issue, [])
        r = evaluate(old, new, issue, days, old_rows, new_rows, actions)
        old_has_edge = any(row["date"] == day and row["kind"] == "path" for row in old_rows)
        has_other = bool(new_rows)
        if old_has_edge and has_other:
            tally["shared"] += 1
            old_raw = daily(old, issue, days, old_rows)[day]["price"]
            new_raw = daily(new, issue, [day], new_rows)[day]["price"]
            raw = _raw_category(old_raw, new_raw)
            tally[raw] += 1
            if raw == "raw_different":
                common = r["value_ok"]
                ratio = r["new_units_per_old_anchor_unit"]
                basis = "UNKNOWN" if ratio is None else "SAME_UNIT" if ratio == 1 else "CONVERTED"
                if common is None:
                    group, direction = "UNKNOWN", "UNKNOWN"
                elif common:
                    group, direction = "EQUAL_IN_COMMON_BASIS", "EQUAL"
                else:
                    group = "DIFFERENT_IN_COMMON_BASIS"
                    direction = "HIGHER" if r["new_price"] > r["old_price"] else "LOWER"
                decomposition[group, basis, direction, r["reason"]] += 1
        elif old_has_edge:
            tally["old_only"] += 1
            tally["old_only_price_known"] += r["old_price"] is not None
            tally["old_only_quantity_known"] += r["old_holder_multiplier"] is not None
        elif has_other:
            tally["new_only"] += 1
            tally["new_only_price_known"] += r["new_local_price"] is not None
        else:
            tally["missing_both_at_edge"] += 1

        if old_rows and not old_has_edge:
            tally["old_missing_right_edge"] += 1
        if r["quantity_ok"] is not True:
            if old_has_edge and has_other:
                tally["shared_quantity_unknown"] += 1
            continue
        tally["quantity_ok"] += 1
        shared_valuation = r["value_ok"]
        changed = shared_valuation is False
        accepted["quantity"][issue] = changed
        if shared_valuation is None:
            tally["valuation_unknown_with_quantity"] += 1
        elif changed:
            tally["valuation_different"] += 1
            old_price, new_price = r["old_price"], r["new_price"]
            assert old_price is not None and new_price is not None
            differences.append((new_price - old_price, (new_price - old_price) / old_price))
        else:
            tally["valuation_equal"] += 1
        if shared_valuation is not None and r["old_full_price_path"]:
            accepted["overwrite"][issue] = changed
            if changed:
                tally["overwritten_chain_edges"] += 1
            else:
                accepted["value"][issue] = False
        if example is None and changed and r["old_full_price_path"]:
            example = (issue, old, new, days, r)
    return tally, accepted, example


COLUMNS = (
    "shared", "raw_equal", "raw_different", "raw_unknown",
    "old_only", "old_only_price_known", "old_only_quantity_known", "new_only", "new_only_price_known",
    "missing_both_at_edge", "old_missing_right_edge", "shared_quantity_unknown", "quantity_ok",
    "valuation_equal", "valuation_different", "valuation_unknown_with_quantity", "overwritten_chain_edges",
)


def _limited_example(root, example, grid, releases):
    issue, old, new, days, expected = example
    reader = iter(feed.frames(releases[old], root, include=INCLUDE, first=new))
    left, right = next(reader), next(reader)
    if next(reader, None) is not None:
        raise ValueError("Лишний кадр в проверке префикса")
    older, edge, newer, actions = _at_boundary(old, new, days, left, right, grid)
    old_rows = older.get(issue, []) + edge.get(issue, [])
    actual = evaluate(old, new, issue, days, old_rows, newer.get(issue, []), actions)
    if actual != expected:
        raise ValueError("Перенос изменился при чтении только префикса")
    prior = units(old, issue, days, old_rows)[days[-1]]
    if prior["basis"] != "OK" or prior["valuation"] is None:
        raise ValueError("Цена прежнего держателя не прошла контроль R127")
    return {
        "old": old, "new": new, "day": days[-1],
        "quantity_ok": True, "value_ok": False,
        "old_price_preserved": actual["old_price"] is not None,
        "assignment_matches_new_first_mark": actual["new_entry_local_price"] == actual["new_local_price"],
        "documented_split": actual["documented_split"],
        "comparison_basis": actual["new_price_basis"],
        "transfer_of_value": "STOP", "delivery": actual["delivery"], "prefix_check": "OK",
    }


def calculate(root):
    schedule = calendar()
    if len(schedule) != 300:
        raise ValueError("Нужны все 300 якорей")
    grid = {old: days for old, _, days, _ in schedule}
    releases = {old: release for old, _, _, release in schedule}
    reader = iter(feed.frames(feed.END, root, include=INCLUDE, first=schedule[0][1]))
    left = next(reader)
    table, decomposition, differences = [], Counter(), []
    chains = {name: Chains() for name in ("quantity", "value", "overwrite")}
    example = None
    for old, new, days, _ in schedule:
        right = None if new == feed.END else next(reader)
        inputs = _at_boundary(old, new, days, left, right, grid)
        tally, accepted, example = _boundary_rows(old, new, days, inputs, decomposition, differences, example)
        table.append({
            "old": old, "new": new, "day": days[-1], "expected_old_sessions": len(days),
            "coverage": "RIGHT_CENSORED" if right is None else "BOTH" if tally["shared"] else (
                "ONE_SIDED" if tally["old_only"] or tally["new_only"] else "NO_S04"
            ),
            **{name: tally[name] for name in COLUMNS},
        })
        for name, tracker in chains.items():
            tracker.add(old, new, accepted[name])
        left = right

    if next(reader, None) is not None:
        raise ValueError("Лишний месяц после правой границы")
    raw = {name: sum(row[name] for row in table) for name in RAW_CONTROL}
    if raw != RAW_CONTROL:
        raise ValueError("Контроль исходных 30 769 пар расходится с R127")
    return {
        "boundaries": table, "decomposition": decomposition, "differences": differences,
        "chains": {name: tracker.finish() for name, tracker in chains.items()},
        "chain_calendar": {old: (days[0], days[-1]) for old, _, days, _ in schedule},
        "example": _limited_example(root, example, grid, releases) if example else {"status": "UNKNOWN"},
        "raw_control": "OK",
    }
