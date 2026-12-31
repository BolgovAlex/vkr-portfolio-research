"""Допуск фиксированных покупок после подтверждения связанных продаж"""

from r140 import feed


def release(t, confirmed):
    """Вернуть все покупки по strict или ожидать без выдачи заявок"""
    if t["kind"] != "MIXED" or not isinstance(confirmed, tuple):
        raise ValueError("Нужен смешанный пакет и кортеж подтверждений")
    amounts = t["amounts"]
    if len(confirmed) != len(amounts) or any(
        type(q) is not int or not 0 <= q <= n for q, n in zip(confirmed, amounts, strict=True)
    ):
        raise ValueError("Подтверждения должны быть целыми в пределах заявок")
    remaining = tuple(n - q for q, n in zip(confirmed, amounts, strict=True))
    if not feed.permit(t, remaining, "strict"):
        return {"status": "WAIT", "buys": ()}
    return {"status": "RELEASE", "buys": tuple((i, t["state"]["delta"][i]) for i in t["buy"])}
