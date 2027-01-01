"""Сводка совместимости прогнозов для пяти уровней доступной выручки"""

from r161.feed import EPS


RATES = (0, 25, 50, 75, 100)
STATES = ("YES", "NO", "UNKNOWN")


def full(row):
    return bool(row["ready"] and row["total"] - row["budget"] <= EPS)


def settlement(panels):
    """Счетчики по фиксированным ставкам доступной выручки"""
    if set(panels) != set(RATES):
        raise ValueError("Требуются пять заданных уровней выручки")
    result = {}
    for rate in RATES:
        all_status = dict.fromkeys(STATES, 0)
        choice_status = dict.fromkeys(STATES, 0)
        funded = 0
        for row in panels[rate]:
            status = row["status"]
            all_status[status] += 1
            if row["choice"]:
                choice_status[status] += 1
            funded += full(row)
        result[str(rate)] = dict(
            choice=sum(choice_status.values()), all_status=all_status,
            choice_status=choice_status, full=funded,
        )
    return result
