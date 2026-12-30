"""Классификация данных о разрыве в границах закончившегося месяца."""

GAP_PRICES = ("absent", "blank", "zero", "quote")
ACTIONS = {"absent": "FIND_EVENT", "out": "FIND_EVENT", "unknown": "VERIFY_ID", "in": "CHECK_MARK"}
LAST_RET = ("numeric", "blank", "letter", "special", "absent")
EVIDENCE_FIELDS = ("sessions", "price", "membership", "last_ret", "p_lag", "q_lag", "ret_offset")


def whole_number(value: str, field: str) -> int:
    if type(value) is not str or not value.isascii() or not value.isdecimal():
        raise ValueError(f"{field} должен содержать неотрицательное целое")
    return int(value)


def evidence(row: dict[str, str]) -> dict[str, str]:
    """Возвращает состояние цепочки, статус кассы и следующий запрос свидетельства."""
    if not isinstance(row, dict):
        raise ValueError("ожидается словарь полей gaps")
    required = {}
    for field in EVIDENCE_FIELDS:
        value = row.get(field)
        if type(value) is not str:
            raise ValueError(f"нет текстового поля {field}")
        required[field] = value

    price, membership, terminal_ret = (required[name] for name in ("price", "membership", "last_ret"))
    if price not in GAP_PRICES or membership not in ACTIONS or terminal_ret not in LAST_RET:
        raise ValueError("неизвестный статус цены, строки или конечного RET")
    absent = price == "absent"
    if absent != (membership == "absent") or absent != (terminal_ret == "absent"):
        raise ValueError("противоречивые статусы отсутствующей конечной строки")

    sessions, strict_lag, quoted_lag = (
        whole_number(required[name], name) for name in ("sessions", "p_lag", "q_lag")
    )
    if not (1 <= strict_lag <= sessions and 0 <= quoted_lag <= strict_lag):
        raise ValueError("недопустимое отставание цепочки")
    offset_text = required["ret_offset"]
    offset = None if offset_text == "none" else whole_number(offset_text, "ret_offset")
    if offset is not None and offset >= strict_lag:
        raise ValueError("первый численный RET вне отрезка от разрыва до end")
    if terminal_ret == "numeric" and offset is None:
        raise ValueError("конечный численный RET отсутствует в остатке цепочки")
    if terminal_ret != "numeric" and offset == strict_lag - 1:
        raise ValueError("первый численный RET в конце противоречит конечному статусу")
    if quoted_lag < strict_lag and offset != 0:
        raise ValueError("расширенная цепочка проходит день разрыва без численного RET")
    if quoted_lag == 0 and (price != "quote" or terminal_ret != "numeric"):
        raise ValueError("для полной расширенной цепочки нужны конечная котировочная оценка и RET")

    if quoted_lag == 0:
        chain = "QUOTE_COMPLETE"
    elif offset is not None:
        chain = "RET_FRAGMENT"
    else:
        chain = "NO_RET_AFTER_BREAK"
    return {"chain": chain, "cash": "UNKNOWN", "action": ACTIONS[membership]}
