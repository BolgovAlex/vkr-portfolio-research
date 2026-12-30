"""Ретроспективный статус возврата цены по наблюдаемому сроку."""

HORIZONS = (1, 5, 21)


def _count(value, field):
    if type(value) is not str or not value.isascii() or not value.isdigit():
        raise ValueError(f"STOP недопустимое целое поле {field}")
    return int(value)


def revisit(row, horizon: int) -> str:
    """Применять к строке, составленной по сессиям, уже наблюдавшимся после end."""
    if type(horizon) is not int or horizon not in HORIZONS:
        raise ValueError("STOP горизонт должен быть 1, 5 или 21 сессия")
    if not isinstance(row, dict):
        raise ValueError("STOP строка gaps должна быть словарем CSV")

    follow = _count(row.get("follow"), "follow")
    if follow > HORIZONS[-1]:
        raise ValueError("STOP follow превышает 21 сессию")

    raw_return = row.get("next_positive")
    if raw_return != "none":
        first_positive = _count(raw_return, "next_positive")
        if not 1 <= first_positive <= follow:
            raise ValueError("STOP первый возврат вне наблюдаемого срока")
        return "RETURNED" if first_positive <= horizon else "NOT_SEEN"

    return "NOT_SEEN" if follow >= horizon else "CENSORED"
