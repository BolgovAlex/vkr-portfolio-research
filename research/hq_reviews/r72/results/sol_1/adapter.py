"""Точная проверка двух цен относительно полосы ±5%"""

from fractions import Fraction


EDGE_BP = 500


def band_of(change_bp: Fraction) -> str:
    if change_bp < -EDGE_BP:
        return "BELOW"
    if change_bp > EDGE_BP:
        return "ABOVE"
    return "INSIDE"


def process(request: dict) -> dict:
    """Вернуть точные изменения и знаки запасов до двух границ"""
    if not isinstance(request, dict) or request.get("op") != "band" or not {"first", "last"} <= request.keys():
        return dict(status="STOP", reason="ожидается запрос band с двумя ценовыми полями")
    first, last = request["first"], request["last"]
    if any(value is not None and (type(value) is not int or value <= 0) for value in (first, last)):
        return dict(status="STOP", reason="известные цены должны быть положительными целыми в центах")
    if first is None or last is None:
        return dict(status="UNKNOWN", reason="одна из двух цен отсутствует")
    change = 10_000 * (Fraction(last, first) - 1)
    return dict(status="OK", change_bp=str(change), lower_bp=str(change + EDGE_BP),
                upper_bp=str(EDGE_BP - change), band=band_of(change))
