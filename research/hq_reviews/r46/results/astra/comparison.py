"""Аддитивные границы и минимальные изменения от WALK"""

from dataclasses import dataclass


def classify(low, high):
    if low > 0:
        return "POSITIVE"
    if high < 0:
        return "NEGATIVE"
    if low == high:
        return "ZERO"
    if low == 0:
        return "NONNEGATIVE"
    if high == 0:
        return "NONPOSITIVE"
    return "BOTH"


def difference(x, y):
    return {i: {s: v - y[i][s] for s, v in row.items()} for i, row in x.items()}


def evaluate(d, vector):
    return sum(row[vector[i]] for i, row in d.items())


def extremes(d):
    cases = next(iter(d.values()))
    sums = {s: sum(row[s] for row in d.values()) for s in cases}
    for space in ("UNIFORM", "SHARED"):
        ends = []
        for pick in (min, max):
            if space == "UNIFORM":
                v = dict.fromkeys(d, pick(sums, key=sums.__getitem__))
            else:
                v = {i: pick(row, key=row.__getitem__) for i, row in d.items()}
            ends.append((evaluate(d, v), v))
        yield space, *ends


def separate(x, y, space):
    """Внешние оценки при раздельных снимках и число конфликтующих координат"""
    def collapse(book):
        return {"all": {s: sum(row[s] for row in book.values())
                        for s in next(iter(book.values()))}}

    if space == "UNIFORM":
        x, y = collapse(x), collapse(y)
    for first, second in ((min, max), (max, min)):
        bound = 0
        conflicts = 0
        for i in x:
            a = first(x[i].values())
            b = second(y[i].values())
            bound += a - b
            if not any(x[i][s] == a and y[i][s] == b for s in x[i]):
                conflicts += 1
        yield bound, conflicts


@dataclass(frozen=True)
class Change:
    goal: str
    status: str
    count: int | None
    before: int | None
    after: int
    vector: dict[str, str]


def changes(d):
    v = dict.fromkeys(d, "WALK")
    start = evaluate(d, v)
    if start == 0:
        return []
    sign = 1 if start > 0 else -1
    gains = []
    for i, row in d.items():
        s = min(row, key=lambda mode: sign * row[mode])
        gain = sign * (row["WALK"] - row[s])
        if gain > 0:
            gains.append((gain, i, s))
    gains.sort(key=lambda item: (-item[0], item[1]))
    found = {}
    value = start
    for k, (gain, i, s) in enumerate(gains, start=1):
        v[i] = s
        before = value
        value -= sign * gain
        if sign * value <= 0 and "LOSS" not in found:
            found["LOSS"] = Change("LOSS", "ATTAINED", k, before, value, v.copy())
        if sign * value < 0:
            found["REVERSAL"] = Change("REVERSAL", "ATTAINED", k, before, value, v.copy())
            break
    for goal in ("LOSS", "REVERSAL"):
        if goal not in found:
            found[goal] = Change(goal, "IMPOSSIBLE", None, None, value, v.copy())
    return list(found.values())
