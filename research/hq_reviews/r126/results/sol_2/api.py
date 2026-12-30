"""Окно завершенных пар и календарная предыстория признаков R126"""

from datetime import date


def _check_calendar(dates, asof, name):
    if not isinstance(dates, (list, tuple)) or not dates or dates[-1] != asof:
        raise ValueError(f"{name} должен заканчиваться точной датой {asof}")
    previous = ""
    for day in dates:
        try:
            canonical = date.fromisoformat(day).isoformat()
        except (TypeError, ValueError):
            raise ValueError(f"{name} содержит некорректную дату ISO") from None
        if canonical != day or day <= previous:
            raise ValueError(f"{name} содержит повтор, нарушение порядка или формата даты {day}")
        previous = day


def window(asof: str, days: list[str], sessions: list[str]) -> dict:
    """Вернуть 60 пар и начало 253 сессий на каждом старте и на сигнале"""
    _check_calendar(days, asof, "Календарь закрытий")
    _check_calendar(sessions, asof, "Календарь сессий")
    months = [int(day[:4]) * 12 + int(day[5:7]) for day in days]
    if len(months) < 62 or any(b != a + 1 for a, b in zip(months, months[1:])):
        raise ValueError(f"Месячный календарь неполон до {asof}")

    last_in_month = {day[:7]: day for day in sessions}
    positions = {day: index for index, day in enumerate(sessions)}
    for day in days:
        if last_in_month.get(day[:7]) != day:
            raise ValueError(f"{day} не совпадает с последней сессией месяца")
    if positions[days[-62]] < 252:
        raise ValueError(f"Нет 253 сессий к первому старту {days[-62]}")

    pairs = [
        {
            "start": start,
            "end": end,
            "first_session": sessions[positions[start] - 252],
            "sessions": positions[end] - positions[start],
        }
        for start, end in zip(days[-62:-2], days[-61:-1], strict=True)
    ]
    return {"asof": asof, "pairs": pairs, "signal_first_session": sessions[positions[asof] - 252]}
