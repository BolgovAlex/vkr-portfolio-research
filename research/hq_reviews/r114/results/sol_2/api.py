"""Оценка остатка по свидетельству на ту же дату."""

PRICE_STATUS = {
    "positive": "MARK",
    "quote": "QUOTE",
    "zero": "UNKNOWN",
    "blank": "UNKNOWN",
    "absent": "UNKNOWN",
}


def mark(price, units, amount, same_basis):
    """Вернуть стоимость в миллионных USD при сопоставимых единицах."""
    if not isinstance(price, str) or price not in PRICE_STATUS:
        raise ValueError("STOP неизвестная категория price")
    if type(units) is not int or units < 0:
        raise ValueError("STOP units должны быть неотрицательным целым числом")
    if same_basis is not None and type(same_basis) is not bool:
        raise ValueError("STOP same_basis должен быть True, False или None")
    if amount is not None and (type(amount) is not int or amount < 0):
        raise ValueError("STOP amount должен быть неотрицательным целым числом или None")
    status = PRICE_STATUS[price]
    if amount == 0 and status in ("MARK", "QUOTE"):
        raise ValueError("STOP ноль противоречит ненулевой отметке")
    if amount is not None and (price in ("blank", "absent") or (price == "zero" and amount != 0)):
        raise ValueError("STOP сумма противоречит категории отсутствующей отметки")

    if units == 0:
        return {"status": "EMPTY", "value": 0}
    if amount is None or same_basis is not True or status == "UNKNOWN":
        return {"status": "UNKNOWN", "value": None}
    return {"status": status, "value": units * amount}


def overlap_bounds(total, unresolved, held):
    """Точные границы числа проблемных остатков при известных мощностях."""
    if any(type(n) is not int for n in (total, unresolved, held)):
        raise ValueError("STOP размеры групп должны быть целыми числами")
    if not 0 <= unresolved <= total or not 0 <= held <= total:
        raise ValueError("STOP размеры остатков или пробелов вне набора")
    return max(0, held + unresolved - total), min(held, unresolved)
