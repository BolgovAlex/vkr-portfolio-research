"""Допущенные связанные заявки из одного готового кандидата"""

from r139 import feed


def ticket(s, mode):
    """Вернуть только допущенные заявки, без обязательного агрегата e"""
    delta = feed.decide(s, mode)
    if delta is None:
        return {"status": "STOP", "delta": None, "buys": 0, "sells": 0}
    buys = sum(q > 0 for q in delta)
    sells = sum(q < 0 for q in delta)
    return {
        "status": "ORDERS" if buys or sells else "EMPTY",
        "delta": delta, "buys": buys, "sells": sells,
    }
