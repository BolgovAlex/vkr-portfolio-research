"""Полное сравнение двух сохраненных префиксов R75"""

import json
from hashlib import sha256


FIRST_SIGNAL = "2019-12-31"
SECOND_SIGNAL = "2020-01-31"
CLOSE_DATES = (
    "2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07", "2020-01-08", "2020-01-09",
    "2020-01-10", "2020-01-13", "2020-01-14", "2020-01-15", "2020-01-16", "2020-01-17",
    "2020-01-21", "2020-01-22", "2020-01-23", "2020-01-24", "2020-01-27", "2020-01-28",
    "2020-01-29", "2020-01-30", "2020-01-31", "2020-02-03",
)
IDENTITIES = (
    ("decision", FIRST_SIGNAL, FIRST_SIGNAL),
    *(("session", FIRST_SIGNAL, day) for day in CLOSE_DATES[:-1]),
    ("decision", SECOND_SIGNAL, SECOND_SIGNAL),
    ("session", SECOND_SIGNAL, CLOSE_DATES[-1]),
)
JANUARY_ROWS = 22
ROW_KEYS = frozenset(("kind", "date", "signal", "payload"))
DECISION_KEYS = frozenset(("account", "stage", "verification", "packet"))
SESSION_KEYS = frozenset(("orders", "market", "income", "advance"))


class Refusal(ValueError):
    def __init__(self, key, reason, index=None):
        super().__init__(reason)
        self.response = {"status": "STOP", "key": key, "reason": reason}
        if index is not None:
            self.response["row_index"] = index


def require(condition, key, reason, index=None):
    if not condition:
        raise Refusal(key, reason, index)


def check_json(value):
    kind = type(value)
    if kind is dict:
        if any(type(key) is not str for key in value):
            raise TypeError("JSON key")
        for item in value.values():
            check_json(item)
    elif kind is list:
        for item in value:
            check_json(item)
    elif value is not None and kind not in (str, bool, int, float):
        raise TypeError("JSON value")


def canonical(value):
    check_json(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("utf-8")


def envelope(raw, model, regime, stage, name):
    require(type(raw) is dict, name, "Нет полного заголовка журнала")
    require((raw.get("model"), raw.get("regime"), raw.get("stage")) == (model, regime, stage),
            name, "Книга, режим или стадия журнала расходятся с запросом")
    rows = raw.get("rows")
    require(type(rows) is list, f"{name}/rows", "Нет списка сохраненных строк", 0)
    return rows


def row_bytes(rows, name, i, identity):
    kind, signal, day = identity
    address = f"{name}/rows/{i}"
    label = f"строка {i + 1} ({day}, {kind})"
    require(i < len(rows), address, f"Отсутствует {label}", i)
    row = rows[i]
    require(type(row) is dict and row.keys() == ROW_KEYS, address, f"Неверные поля, {label}", i)
    require((row["kind"], row["signal"], row["date"]) == identity,
            address, f"Порядок, день или сигнал расходятся с календарем, {label}", i)
    payload = row["payload"]
    fields = DECISION_KEYS if kind == "decision" else SESSION_KEYS
    require(type(payload) is dict and payload.keys() == fields, address, f"Неверные поля payload, {label}", i)
    for field in sorted(fields):
        value = payload[field]
        valid = type(value) is list if field == "orders" else type(value) is dict and bool(value)
        require(valid, f"{address}/payload/{field}", f"Неполный payload, поле {field}, {label}", i)
    try:
        return canonical(row)
    except (TypeError, ValueError, RecursionError) as error:
        raise Refusal(address, f"Неканоническая структура JSON, {label}", i) from error


def process(request):
    """Вернуть контрольные суммы только для полного совпадения двух префиксов"""
    try:
        require(type(request) is dict and request.get("op") == "compare_prefix", "op", "Ожидается операция compare_prefix")
        model, regime = request.get("model"), request.get("regime")
        require(type(model) is str and model in ("H", "B", "M") and type(regime) is str and regime in ("0", "1", "2"),
                "identity", "Неверная книга или режим запроса")
        dates = request.get("dates")
        require(type(dates) is list and len(dates) == len(CLOSE_DATES), "dates", "Ожидаются ровно 22 даты до 03.02")
        for i, expected in enumerate(CLOSE_DATES):
            require(dates[i] == expected, f"dates/{i}", f"Дата календаря в позиции {i + 1} должна быть {expected}")
        left = envelope(request.get("prefix"), model, regime, "prefix", "prefix")
        right = envelope(request.get("year_start"), model, regime, "year", "year_start")
        encoded = []
        for i, identity in enumerate(IDENTITIES):
            a = row_bytes(left, "prefix", i, identity)
            b = row_bytes(right, "year_start", i, identity)
            require(a == b, f"rows/{i}", f"Содержимое расходится в строке {i + 1} ({identity[2]}, {identity[0]})", i)
            encoded.append(a)
        require(len(left) == len(right) == len(IDENTITIES), "rows/24", "Лишняя строка за границей 03.02", 24)
        return {
            "status": "OK", "equal": True, "rows": len(encoded),
            "january_sha256": sha256(b"[" + b",".join(encoded[:JANUARY_ROWS]) + b"]").hexdigest(),
            "through_feb03_sha256": sha256(b"[" + b",".join(encoded) + b"]").hexdigest(),
        }
    except Refusal as error:
        return error.response
