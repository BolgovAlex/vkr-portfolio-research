"""Перенос проверенного первого закрытия R176"""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from r176 import feed


def _same_tree(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(
            _same_tree(actual[key], value) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(
            _same_tree(a, b) for a, b in zip(actual, expected, strict=True)
        )
    return actual == expected


def _validate(snapshot):
    feed.require(type(snapshot) is dict, "Объект снимка")
    state = snapshot.get("state")
    feed.require(type(state) is dict and type(state.get("qty")) is dict, "Позиции снимка")
    k = state["qty"].get("I")
    feed.require(type(k) is int and 0 <= k <= 80, "Количество I")
    # Только факты первого месяца. Календарь сам останавливается на первом закрытии
    feed.require(_same_tree(snapshot, feed.first(k)), "Снимок первого закрытия")


def encode(snapshot):
    """Вернуть канонический текст без изменения входного снимка"""
    _validate(snapshot)
    return json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        feed.require(key not in result, "Повтор ключа в снимке")
        result[key] = value
    return result


def _reject_real(_):
    raise ValueError("В снимке допустимы только целые числа")


def decode(text):
    """Проверить текст и экономическую согласованность первого закрытия"""
    feed.require(type(text) is str, "Текст снимка")
    try:
        snapshot = json.loads(
            text, object_pairs_hook=_unique_pairs, parse_float=_reject_real, parse_constant=_reject_real,
        )
    except (ValueError, RecursionError):
        raise ValueError("Нарушен формат JSON снимка") from None
    _validate(snapshot)
    return snapshot


def save(path, snapshot):
    """Опубликовать готовые байты под новым именем, сохранив прежний файл при конфликте"""
    feed.require(isinstance(path, Path), "Путь снимка")
    data = encode(snapshot).encode("utf-8")
    temporary = None
    try:
        with NamedTemporaryFile(mode="wb", prefix=".r176-", dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            file.write(data)
        path.hardlink_to(temporary)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load(path):
    """Прочитать UTF-8 и повторить все проверки снимка"""
    feed.require(isinstance(path, Path), "Путь снимка")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        raise ValueError("Чтение снимка") from None
    return decode(text)


def study():
    snapshots = [feed.first(k) for k in range(81)]
    cash = [snapshot["state"]["cash"] for snapshot in snapshots]
    requirements = [sum(snapshot["state"]["due"].values()) for snapshot in snapshots]
    feed.require(min(requirements) == max(requirements), "Единая сумма требований")

    # Цена первого закрытия и комиссия принятого модуля исполнения R175
    price = snapshots[0]["prices"]["I"]
    one_share = feed.old.order("I", 1, price)
    fee = feed.execute(one_share, 1, {"price": price, "size": 1})["fee"]
    unit_cost = price * feed.CENT + fee
    extras = [
        (c + due) // unit_cost - c // unit_cost
        for c, due in zip(cash, requirements, strict=True)
    ]
    return {
        "snapshots": len(snapshots),
        "cash_min": min(cash),
        "cash_max": max(cash),
        "excess_micro": requirements[0],
        "extra_qty_min": min(extras),
        "extra_qty_max": max(extras),
    }
