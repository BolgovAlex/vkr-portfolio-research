"""Точные границы концентрации по независимым поправкам"""

from dataclasses import dataclass
from fractions import Fraction


@dataclass(frozen=True)
class Delta:
    sid: str
    nav: int
    equity: int


@dataclass(frozen=True)
class Affine:
    start: int
    steps: tuple[int, ...]

    def at(self, selected):
        return self.start + sum(self.steps[i] for i in selected)

    def extreme(self, sign):
        return tuple(i for i, change in enumerate(self.steps) if sign * change > 0)

    def first_negative(self):
        if self.start < 0:
            return ()
        current = self.start
        count = None
        for size, step in enumerate(sorted(self.steps), 1):
            current += step
            if current < 0:
                count = size
                break
        if count is None:
            return None

        selected = []
        subtotal = self.start
        for i, step in enumerate(self.steps):
            remaining = count - len(selected) - 1
            suffix = self.steps[i + 1:]
            if len(suffix) >= remaining and subtotal + step + sum(sorted(suffix)[:remaining]) < 0:
                selected.append(i)
                subtotal += step
                if len(selected) == count:
                    return tuple(selected)
        raise AssertionError("Не найден достигающий набор")


@dataclass(frozen=True)
class Space:
    nav: int
    equity: int
    values: dict[str, int]
    deltas: tuple[Delta, ...]

    def equity_rule(self):
        return Affine(4 * self.nav - 5 * self.equity, tuple(4 * d.nav - 5 * d.equity for d in self.deltas))

    def issue_rule(self, sid):
        steps = tuple(d.nav - 10 * d.equity if d.sid == sid else d.nav for d in self.deltas)
        return Affine(self.nav - 10 * self.values.get(sid, 0), steps)

    def at(self, selected):
        nav = self.nav + sum(self.deltas[i].nav for i in selected)
        values = dict(self.values)
        for i in selected:
            delta = self.deltas[i]
            values[delta.sid] = self.values.get(delta.sid, 0) + delta.equity
        largest = max(values.values())
        sid = min(key for key, value in values.items() if value == largest)
        return nav - 10 * largest, sid

    def issue_candidates(self):
        return tuple(sorted(set(self.values) | {d.sid for d in self.deltas}))

    def best_issue_floor(self):
        """Перебрать возможные максимальные оценки и поднять NAV под каждым потолком"""
        initial = [self.values.get(d.sid, 0) for d in self.deltas]
        corrected = [value + d.equity for value, d in zip(initial, self.deltas, strict=True)]
        priced = {d.sid for d in self.deltas}
        unchanged = max((value for sid, value in self.values.items() if sid not in priced), default=0)
        candidates = []
        for cap in sorted({unchanged, *initial, *corrected}):
            if cap < unchanged or any(min(a, b) > cap for a, b in zip(initial, corrected, strict=True)):
                continue
            selected = tuple(i for i, (a, b, d) in enumerate(zip(initial, corrected, self.deltas, strict=True))
                             if b <= cap and (a > cap or d.nav > 0))
            score, _ = self.at(selected)
            candidates.append((-score, len(selected), selected))
        return min(candidates)[2]

    def first_issue_violation(self):
        candidates = [selected for sid in self.issue_candidates()
                      if (selected := self.issue_rule(sid).first_negative()) is not None]
        return min(candidates, key=lambda selected: (len(selected), selected)) if candidates else None

    def worst_issue_floor(self):
        candidates = []
        for sid in self.issue_candidates():
            equation = self.issue_rule(sid)
            selected = equation.extreme(-1)
            candidates.append((equation.at(selected), len(selected), selected))
        return min(candidates)[2]

    def encode(self, selected):
        return sum(1 << i for i in selected), " ".join(self.deltas[i].sid for i in selected)


def bound_row(space, limit):
    if limit == "80":
        rule = space.equity_rule()
        low, high, break_set = rule.extreme(-1), rule.extreme(1), rule.first_negative()
        at, divisor = lambda selected: (rule.at(selected), None), 5
    else:
        low, high, break_set = space.worst_issue_floor(), space.best_issue_floor(), space.first_issue_violation()
        at, divisor = space.at, 10
    low_score, low_issue = at(low)
    high_score, high_issue = at(high)
    low_mask, low_keys = space.encode(low)
    high_mask, high_keys = space.encode(high)
    if break_set is not None:
        violation_score, violation_issue = at(break_set)
        assert violation_score < 0
        witness_mask, witness_keys = space.encode(break_set)
    else:
        violation_score, violation_issue = low_score, low_issue
        witness_mask, witness_keys = low_mask, low_keys
    return dict(
        limit=limit, min_micro=Fraction(low_score, divisor), max_micro=Fraction(high_score, divisor),
        min_mask=low_mask, min_keys=low_keys, min_issue=low_issue, max_mask=high_mask, max_keys=high_keys,
        max_issue=high_issue, status="VIOLATION_REACHABLE" if break_set is not None else "VIOLATION_UNREACHABLE",
        min_corrections=len(break_set) if break_set is not None else None,
        witness_mask=witness_mask, witness_keys=witness_keys, witness_issue=violation_issue,
        witness_slack_micro=Fraction(violation_score, divisor),
    )
