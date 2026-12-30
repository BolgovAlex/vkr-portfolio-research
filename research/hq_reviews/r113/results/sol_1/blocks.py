"""Точный оборот и потеря законченного блока TEST."""

from fractions import Fraction


MODELS = ("H", "B", "M")
FIRST = 72
PAST_END = 600
LENGTH = 12


def integer(row, name):
    value = row.get(name)
    if type(value) is int:
        return value
    if type(value) is str:
        try:
            return int(value)
        except ValueError:
            pass
    raise ValueError(f"STOP: ожидается целое поле {name}")


def block(rows):
    """Вернуть начальный NAV, конечный NAV, потерю и оборот блока."""
    if type(rows) is not list or len(rows) != LENGTH or any(type(r) is not dict for r in rows):
        raise ValueError("STOP: ожидаются 12 строк ledger")
    model = rows[0].get("model")
    if model not in MODELS or any(r.get("model") != model for r in rows):
        raise ValueError("STOP: блок должен относиться к одному известному счету")
    steps = [integer(r, "step") for r in rows]
    start_step = steps[0]
    if (start_step < FIRST or start_step + LENGTH > PAST_END or (start_step - FIRST) % LENGTH
            or steps != list(range(start_step, start_step + LENGTH))):
        raise ValueError("STOP: нарушены порядок шагов или границы блока")
    before = [integer(r, "nav") for r in rows]
    after = [integer(r, "nav_after") for r in rows]
    gross = [integer(r, "gross") for r in rows]
    if before[0] <= 0 or any(v < 0 for v in before + after + gross):
        raise ValueError("STOP: некорректный NAV или оборот")
    if before[1:] != after[:-1]:
        raise ValueError("STOP: нарушен перенос NAV в блоке")
    start, end = before[0], after[-1]
    return start, end, Fraction(start - end, start), Fraction(LENGTH * sum(gross), sum(before))
