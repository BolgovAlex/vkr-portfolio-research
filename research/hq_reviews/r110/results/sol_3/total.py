"""Полная доходность одной старой акции по одной версии входов R110."""

from fractions import Fraction

EVENT_FIELDS = ("mode", "num", "den", "cash", "complete")


def total(
    p0: int | None,
    p1: int | None,
    event: dict[str, int | str] | None,
) -> Fraction | None:
    """Возвращает точную доходность или None при отсутствии экономического факта."""
    for name, price in (("p0", p0), ("p1", p1)):
        if price is not None and (type(price) is not int or price <= 0):
            raise ValueError(f"{name} должна быть положительным целым числом центов или None")

    if event is None:
        return None
    if type(event) is not dict or set(event) != set(EVENT_FIELDS):
        raise ValueError("event должен содержать ровно mode, num, den, cash, complete")

    mode = event["mode"]
    if type(mode) is not str or mode not in ("LIVE", "EXIT"):
        raise ValueError("mode должен быть строкой LIVE или EXIT")
    for field in EVENT_FIELDS[1:]:
        if type(event[field]) is not int:
            raise ValueError(f"{field} должен быть целым числом")
    num, den, cash, complete = (event[name] for name in EVENT_FIELDS[1:])
    if num < 0 or den <= 0 or cash < 0 or complete not in (0, 1):
        raise ValueError("недопустимые количество, выплата или флаг полноты")
    if mode == "LIVE" and num == 0:
        raise ValueError("LIVE требует положительного количества новых акций")
    if mode == "EXIT" and (num, den) != (0, 1):
        raise ValueError("EXIT требует num=0 и den=1")

    if p0 is None or complete == 0:
        return None
    if mode == "EXIT":
        return Fraction(cash, p0) - 1
    if p1 is None:
        return None
    return (Fraction(num, den) * p1 + cash) / p0 - 1
