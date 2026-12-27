"""Независимая сверка одной условной проводки R73"""


CENT_MICRO = 10_000
FIELDS = ("bp", "sent", "filled", "limit_cents", "price_cents", "fee_micro", "cash_micro", "held")


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.response = {"status": status, "key": key, "reason": reason}


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Refusal(status, key, reason)


def process(request):
    """Проверить подачу, исполнение и остатки в целых денежных единицах"""
    try:
        require(isinstance(request, dict) and request.get("op") == "settle", "op", "Ожидается операция settle")
        for field in FIELDS:
            require(request.get(field) is not None, field, "Нет обязательного поля проводки", "UNKNOWN")
            require(type(request[field]) is int, field, "Ожидается целое число")
        bp, sent, filled, limit, price, fee, cash, held = (request[field] for field in FIELDS)
        require(bp in (3, 10), "bp", "Ожидается тариф 3 или 10 б.п.")
        for name, value in (("limit_cents", limit), ("price_cents", price)):
            require(value > 0, name, "Цена должна быть положительной")
        for name, value in (("fee_micro", fee), ("cash_micro", cash), ("held", held)):
            require(value >= 0, name, "Сумма или остаток должны быть неотрицательными")

        reserve = max(sent, 0) * limit * (CENT_MICRO + bp)
        require(reserve <= cash, "reserve_micro", "Лимитный резерв покупок превышает свободную кассу")
        require(held + min(sent, 0) >= 0, "held", "Подано больше акций, чем имеется")
        eligible = sent > 0 and price <= limit or sent < 0 and price >= limit
        require(filled == (sent if eligible else 0), "filled", "Количество расходится с лимитом или подачей")
        require(fee == abs(filled) * price * bp, "fee_micro", "Комиссия расходится с количеством, ценой или тарифом")

        nominal = abs(filled) * price * CENT_MICRO
        cash_after = cash - (nominal + fee if filled > 0 else 0)
        pending = nominal - fee if filled < 0 else 0
        shares_after = held + filled
        nav_delta = cash_after + pending + shares_after * price * CENT_MICRO - (cash + held * price * CENT_MICRO)
        return {"status": "OK", "cash_after_micro": cash_after, "pending_micro": pending,
                "shares_after": shares_after, "nav_delta_micro": nav_delta}
    except Refusal as error:
        return error.response
