"""Точные целые и дробные права по одной ветви преобразования."""

from fractions import Fraction


def stock_ratio(row):
    """Вернуть коэффициент преобразования или None."""
    if not isinstance(row, dict) or row.get("kind") not in ("CONVERSION", "VENUE"):
        raise ValueError("STOP: неверный вид события")
    raw = row.get("ratio")
    if type(raw) is not str:
        raise ValueError("STOP: ratio должен быть текстовым полем")
    if raw == "":
        return None
    try:
        ratio = Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError("STOP: неверный коэффициент акций") from error
    if ratio < 0:
        raise ValueError("STOP: отрицательный коэффициент акций")
    return ratio if row["kind"] == "CONVERSION" else None


def exchange(row, quantity):
    """Разложить условное право на целые акции и точную дробь."""
    if quantity is not None and (type(quantity) is not int or quantity < 0):
        raise ValueError("STOP: количество должно быть неотрицательным целым или None")
    ratio = stock_ratio(row)
    block = ratio.denominator if ratio else None
    if quantity == 0 or ratio == 0:
        return {"whole": 0, "fraction": Fraction(0), "block": block}
    if quantity is None or ratio is None:
        return {"whole": None, "fraction": Fraction(0) if block == 1 else None, "block": block}
    whole, residual = divmod(quantity * ratio.numerator, block)
    return {"whole": whole, "fraction": Fraction(residual, block), "block": block}
