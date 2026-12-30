"""Проверка одной денежной и позиционной записи R113 по строкам ордеров."""

from collections import Counter

MODELS = ("H", "B", "M")
MICRO_PER_CENT = 10_000
FEE_PER_CENT = 3
BUY_PER_CENT = MICRO_PER_CENT + FEE_PER_CENT
SALE_PER_CENT = MICRO_PER_CENT - FEE_PER_CENT
MONEY_FIELDS = ("paid", "sales", "earned", "cash", "claims", "nav_after")
TOTAL_FIELDS = ("reserve", "orders", "fills", "gross", "mark_value", "fee", "slippage", "revaluation")


def require(condition, label, reason):
    if not condition:
        raise ValueError(f"{label} - {reason}")


def integer(row, name, label, *, optional=False):
    value = row.get(name)
    if optional and value == "":
        return None
    if type(value) is not str or value == "":
        raise ValueError(f"{label} - поле {name} должно быть текстом целого числа")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"{label} - неверное целое поле {name}") from error


def step_key(row):
    require(type(row) is dict, "CSV", "ожидается словарь строки")
    model, budget = row.get("model"), row.get("budget")
    require(model in MODELS and budget == "1", (model, budget), "неизвестный счет или бюджет")
    step = integer(row, "step", (model, budget))
    require(step >= 0, (model, budget, step), "отрицательный шаг")
    return model, budget, step


def inspect_order(row, key, gate):
    require(step_key(row) == key, key, "строка другого счета или шага")
    security = row.get("key")
    require(type(security) is str and bool(security), key, "пустой ключ выпуска")
    label = (*key, security)
    fields = ("active", "selected", "old", "target", "initial", "conditional", "sent", "filled",
              "after", "mark", "close", "units", "dividend", "sale")
    values = {name: integer(row, name, label) for name in fields}
    active, selected = values["active"], values["selected"]
    old, after, fill = values["old"], values["after"], values["filled"]
    initial, conditional, sent = values["initial"], values["conditional"], values["sent"]
    limit = integer(row, "limit", label, optional=True)
    price = integer(row, "price", label, optional=True)
    required = integer(row, "required", label, optional=True)

    require(active in (0, 1) and selected in (0, 1) and selected <= active, label, "неверный флаг состава")
    require(min(old, after, values["target"], values["units"], values["dividend"], values["sale"]) >= 0,
            label, "отрицательное количество, право или выручка")
    require(old > 0 or selected, label, "строка вне позиций и выделенного состава")
    require(selected or values["target"] == 0, label, "ненулевая цель вне выделенного состава")
    require(values["mark"] > 0 and values["close"] > 0, label, "неположительная отметка")
    require((limit is not None) == (initial != 0) and (limit is None or limit > 0), label, "неверный лимит")
    require((price is not None) == (sent != 0) and (price is None or price > 0), label, "неверная цена предложения")

    if initial < 0:
        require(initial == conditional == sent and -sent <= old, label, "не сходится подача продажи")
    else:
        require(0 <= conditional <= initial, label, "неверное условное количество покупки")
        require(sent == (conditional if gate == "ADMITTED" else 0), label, "подача покупки противоречит допуску")
        require(initial == 0 or selected, label, "покупка вне выделенного состава")

    execution = 0
    if sent > 0 and price <= limit:
        execution = sent
    if sent < 0 and price >= limit:
        execution = sent
    require(fill == execution and after == old + fill, label, "не сходится исполнение или конечный остаток")
    if gate == "NO_GUARANTEE":
        require(required is None, label, "обязательная строка при отсутствии гарантии")
    else:
        require(required in (0, 1) and (required == 0 or sent < 0), label, "неверная обязательная продажа")

    execution_price = price if sent else 0
    sale = max(0, -fill) * execution_price * SALE_PER_CENT
    require(values["dividend"] == old * values["units"], label, "начисление расходится с прежним количеством")
    require(values["sale"] == sale, label, "не сходится чистая выручка")
    return {
        "security": security, **values, "price": execution_price, "limit": limit,
        "required": required == 1, "confirmed": required == 1 and fill < 0,
    }


def check_step(row: dict[str, str], orders: list[dict[str, str]]) -> tuple[int, int, int, int, int, int]:
    """Возвращает paid, sales, earned, cash, claims и nav_after в миллионных USD."""
    key = step_key(row)
    require(type(orders) is list and bool(orders), key, "неполный список ордеров")
    gate, action = row.get("gate"), row.get("action")
    require(gate in ("ADMITTED", "SALE_FAILED", "NO_GUARANTEE"), key, "неизвестный допуск")
    require(action in ("FULL", "CUT", "STOP") and (action == "STOP") == (gate == "NO_GUARANTEE"),
            key, "действие противоречит допуску")
    opening, nav = (integer(row, name, key) for name in ("opening", "nav"))
    sums = Counter()
    seen = set()
    for item in orders:
        order = inspect_order(item, key, gate)
        security = order["security"]
        require(security not in seen, key, f"повтор выпуска {security}")
        seen.add(security)
        sent, fill, price = order["sent"], order["filled"], order["price"]
        old, after, mark, close = order["old"], order["after"], order["mark"], order["close"]
        turnover = abs(fill) * price
        sums["paid"] += max(0, fill) * price * BUY_PER_CENT
        sums["sales"] += order["sale"]
        sums["earned"] += order["dividend"]
        sums["reserve"] += sent * order["limit"] * BUY_PER_CENT if sent > 0 else 0
        sums["orders"] += int(sent != 0)
        sums["fills"] += int(fill != 0)
        sums["gross"] += turnover * MICRO_PER_CENT
        sums["mark_value"] += abs(fill) * mark * MICRO_PER_CENT
        sums["fee"] += turnover * FEE_PER_CENT
        sums["slippage"] += fill * (price - mark) * MICRO_PER_CENT
        sums["revaluation"] += after * (close - mark) * MICRO_PER_CENT
        sums["holdings_open"] += old * mark * MICRO_PER_CENT
        sums["holdings_close"] += after * close * MICRO_PER_CENT
        sums["required"] += order["required"]
        sums["confirmed"] += order["confirmed"]

    required, confirmed = (integer(row, field, key, optional=True) for field in ("required", "confirmed"))
    if gate == "NO_GUARANTEE":
        require(required is None and confirmed is None, key, "обязательные продажи при STOP")
    else:
        require(required == sums["required"] and confirmed == sums["confirmed"] and 0 <= confirmed <= required <= 1,
                key, "не сходится подтверждение обязательных продаж")
        require((confirmed == required) == (gate == "ADMITTED"), key, "не сходится допуск по продажам")

    paid, sales, earned = (sums[field] for field in MONEY_FIELDS[:3])
    cash, claims = opening - paid, sales + earned
    nav_after = cash + claims + sums["holdings_close"]
    require(nav == opening + sums["holdings_open"], key, "не сходится оценка открытия")
    require(0 <= paid <= sums["reserve"] <= opening, key, "списание или резерв превышает доступную сумму")
    require(nav_after == nav + sums["revaluation"] - sums["slippage"] - sums["fee"] + earned,
            key, "не сходится денежное разложение закрытия")
    result = paid, sales, earned, cash, claims, nav_after
    for field, value in zip(MONEY_FIELDS, result, strict=True):
        require(integer(row, field, key) == value, key, f"не сходится {field}")
    for field in TOTAL_FIELDS:
        require(integer(row, field, key) == sums[field], key, f"не сходится {field}")
    return result
