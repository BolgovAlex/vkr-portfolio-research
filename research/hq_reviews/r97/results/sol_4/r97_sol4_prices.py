"""Целочисленная цена исполнения и общие правила проверки Sol 4"""

from datetime import date

BP = 10_000
SLIP_BP = 10
FEE_BP = 3
CENT_MICRO = 10_000
YEARS = ("2019", "2021")
MODELS = ("H", "B", "M")
SYNTHETIC_IDS = frozenset(f"CUSIP.ZZ{number:07d}" for number in range(1, 18))


class Issue(ValueError):
    def __init__(self, status: str, key: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.key = key

    def result(self) -> dict:
        return {"status": self.status, "issues": [{"key": self.key, "reason": str(self)}]}


def check(condition: bool, key: str, reason: str) -> None:
    if not condition:
        raise Issue("STOP", key, reason)


def need(row: dict, name: str, key: str):
    value = row.get(name)
    if value is None or value == "UNKNOWN":
        raise Issue("UNKNOWN", key, f"MISSING_{name.upper()}")
    return value


def integer(row: dict, name: str, key: str, lower: int | None = None) -> int:
    value = need(row, name, key)
    check(type(value) is int and (lower is None or value >= lower), key, "INVALID_INTEGER")
    return value


def iso(value, key: str) -> str:
    check(isinstance(value, str), key, "INVALID_DATE")
    try:
        valid = date.fromisoformat(value).isoformat() == value
    except ValueError as error:
        raise Issue("STOP", key, "INVALID_DATE") from error
    check(valid, key, "INVALID_DATE")
    return value


def identifier(value, key: str) -> str:
    check(isinstance(value, str) and value in SYNTHETIC_IDS, key, "R82_SYNTHETIC_ID_REQUIRED")
    return value


def shifted_price(close_cents: int, change: int) -> int:
    """Неблагоприятная цена заявки после округления сдвига вверх"""

    tick = (close_cents * SLIP_BP + BP - 1) // BP
    return close_cents + tick if change > 0 else close_cents - tick


def within_limit(price: int, change: int, limit: int) -> bool:
    return price <= limit if change > 0 else price >= limit


def commission(filled: int, price: int) -> int:
    return FEE_BP * abs(filled) * price


def price_cost(filled: int, close_cents: int, price: int) -> int:
    return filled * (price - close_cents) * CENT_MICRO


def continuous_cost(filled: int, close_cents: int) -> int:
    # CENT_MICRO равен BP, поэтому дробь сокращается до целого
    return abs(filled) * close_cents * SLIP_BP
