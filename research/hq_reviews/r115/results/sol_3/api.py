"""Денежные требования по отдельным границам обмена и дивиденда."""

from datetime import date
from fractions import Fraction


def rate(row: dict[str, str], field: str) -> Fraction | None:
    value = row.get(field)
    if type(value) is not str:
        raise ValueError(f"{field} должен быть текстовым полем")
    if value == "":
        return None
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"неверная ставка {field}") from error
    if result < 0:
        raise ValueError(f"отрицательная ставка {field}")
    return result


def has_special(row: dict[str, str]) -> bool:
    return row["special"] != "" or bool(row.get("record", ""))


def _quantity(value: int | None, field: str) -> None:
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{field} должен быть неотрицательным целым или None")


def _amount(unit: Fraction | None, shares: int | None) -> Fraction | int | None:
    if unit == 0 or shares == 0:
        return 0
    if unit is None or shares is None:
        return None
    return unit * shares


def claims(
    row: dict[str, str], quantity: int | None, record_quantity: int | None,
) -> dict[str, Fraction | int | None]:
    """Рассчитывает условные права одной ветви и проводку только по этим данным."""
    if not isinstance(row, dict):
        raise ValueError("ожидается словарь условий")
    _quantity(quantity, "quantity")
    _quantity(record_quantity, "record_quantity")
    exchange_rate = rate(row, "cash")
    special_rate = rate(row, "special")
    record = row.get("record", "")
    if type(record) is not str:
        raise ValueError("record должен быть текстовым полем")
    if record and date.fromisoformat(record).isoformat() != record:
        raise ValueError("неверный формат даты record")

    return {
        "exchange_cash": _amount(exchange_rate, quantity),
        "special_cash": _amount(special_rate, record_quantity) if has_special(row) else None,
        "free_delta": 0,
    }
