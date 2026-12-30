"""Проверка условия цены для уже наблюдавшейся подачи"""

from fractions import Fraction


def within(sent, limit, price):
    """Вернуть выполнение лимита для покупки или продажи"""
    if type(sent) is not int:
        raise ValueError("STOP: изменение количества должно быть целым")
    if not isinstance(limit, Fraction) or limit <= 0:
        raise ValueError("STOP: лимит должен быть положительной дробью")
    if price is not None and (not isinstance(price, Fraction) or price <= 0):
        raise ValueError("STOP: цена должна быть положительной дробью или None")
    if price is None or sent == 0:
        return None
    return price <= limit if sent > 0 else price >= limit
