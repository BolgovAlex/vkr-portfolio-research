"""Проверка сохраненных заявок TEST и точная стоимость состоявшихся сделок."""

MICRO_PER_CENT = 10_000
MICRO_PER_USD = 1_000_000
MODELS = ("H", "B", "M")
AMOUNTS = ("gross", "mark_value", "fee", "slippage")


def require(ok, reason):
    if not ok:
        raise ValueError(f"STOP {reason}")


def integer(row, name):
    """Целое из словаря строк csv.DictReader."""
    raw = row.get(name)
    if raw in (None, ""):
        raise ValueError(f"UNKNOWN отсутствует {name}")
    require(type(raw) is str, f"поле {name} должно быть строкой CSV")
    digits = raw.removeprefix("-")
    require(digits.isascii() and digits.isdigit(), f"поле {name} должно быть целым")
    return int(raw)


def decision_key(row):
    model, step = row.get("model"), integer(row, "step")
    require(model in MODELS and step >= 0, "неверный ключ решения TEST")
    return model, step


def inspect_order(row):
    """Проверить цену и количественную цепочку одной опубликованной строки."""
    require(isinstance(row, dict), "строка заявки должна быть словарем CSV")
    initial, allowed, sent, filled, mark = (integer(row, name) for name in
                                           ("initial", "conditional", "sent", "filled", "mark"))
    limit, required, offer = (None if row.get(name) == "" else integer(row, name)
                              for name in ("limit", "required", "price"))
    require(mark > 0 and required in (None, 0, 1), "неверная отметка или флаг обязательной продажи")
    require(required != 1 or initial < 0, "обязательность только у исходной продажи")
    sign = (initial > 0) - (initial < 0)
    if not sign:
        require(allowed == sent == filled == 0 and limit is None and offer is None,
                "ненулевая фаза или открытая цена при отсутствии исходной подачи")
    else:
        require(0 <= sign * filled <= sign * sent <= sign * allowed <= abs(initial),
                "несовместимые знак или размеры фаз")
        if sign < 0:
            require(initial == allowed == sent, "исходная продажа изменилась до подачи")
        if limit is None:
            raise ValueError("UNKNOWN лимит исходной подачи")
        require(limit == mark + sign * (mark // 1000), "лимит расходится с шагом цены")

    gap = None
    if sent:
        if offer is None:
            raise ValueError("UNKNOWN предложение отправленной заявки")
        require(offer > 0, "неположительная цена предложения")
        gap = sign * (offer - mark)
        require(filled == (sent if gap <= mark // 1000 else 0), "исполнение расходится с лимитом или частичное")
    else:
        require(offer is None, "предложение раскрыто до отправки заявки")

    cents = abs(filled) * offer if filled and offer is not None else 0
    return {
        "initial": initial, "conditional": allowed, "sent": sent, "filled": filled, "mark": mark,
        "limit": limit, "required": required, "price": offer, "sign": sign, "gap": gap,
        "gross": cents * MICRO_PER_CENT, "mark_value": abs(filled) * mark * MICRO_PER_CENT,
        "fee": 3 * cents, "slippage": abs(filled) * (gap or 0) * MICRO_PER_CENT,
    }


def inspect_package(orders):
    """Восстановить допуск покупок из обязательных продаж пакета."""
    checked, decision, seen = [], None, set()
    for source in orders:
        require(isinstance(source, dict), "строка заявки должна быть словарем CSV")
        key = source.get("key")
        require(isinstance(key, str) and bool(key) and key not in seen, "отсутствующий или повторный ключ выпуска")
        seen.add(key)
        current = decision_key(source)
        if decision is None:
            decision = current
        require(current == decision, "в одном пакете разные model,step")
        checked.append(inspect_order(source))
    if not checked:
        return "ADMITTED", checked
    missing_certificate = [row["required"] is None for row in checked]
    require(all(missing_certificate) or not any(missing_certificate), "смешаны пустые и известные флаги пакета")
    required = [row for row in checked if row["required"] == 1]
    require(len(required) <= 1, "бюджет обязательных продаж превышен")
    if all(missing_certificate):
        gate = "NO_GUARANTEE"
    elif any(not row["filled"] for row in required):
        gate = "SALE_FAILED"
    else:
        gate = "ADMITTED"
    for row in checked:
        if row["sign"] > 0:
            if gate == "NO_GUARANTEE":
                require(row["conditional"] == 0, "условная покупка при отсутствии гарантии")
            require(row["sent"] == (row["conditional"] if gate == "ADMITTED" else 0),
                    "подача покупки расходится с допуском")
    return gate, checked


def costs(orders) -> tuple[int, int, int, int]:
    """Вернуть оборот, объем по отметкам, комиссию и проскальзывание в микро-USD."""
    _, rows = inspect_package(orders)
    return (sum(row["gross"] for row in rows), sum(row["mark_value"] for row in rows),
            sum(row["fee"] for row in rows), sum(row["slippage"] for row in rows))
