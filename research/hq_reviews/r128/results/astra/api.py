"""Знак завершенного примера на составе его начала, без файлов и обучения"""

from math import isfinite


NAMES = ("snapshot", "s03", "yahoo_long", "fnspid", "kibot", "yahoo")
_FLAGS = ("eight", "full", "identified", "leaving")
_ALLOWED = frozenset((*NAMES, "s02"))


def _sign(x, name):
    if type(x) not in (int, float) or not isfinite(x):
        raise ValueError(f"{name} - требуется конечное изменение")
    return (x > 0) - (x < 0)


def classify(examples, extra=None):
    """Дополнение Sol 4 подается после проверки карантина и времени на сигнале"""
    if not isinstance(examples, dict):
        raise ValueError("examples - нужен словарь по составу старта")
    if extra is None:
        extra = {}
    if not isinstance(extra, dict) or extra.keys() - examples.keys():
        raise ValueError("extra - нужен словарь без чужих меток")
    result = {}
    for ticker, row in examples.items():
        if not isinstance(ticker, str) or not ticker.strip() or not isinstance(row, dict):
            raise ValueError("examples - неверный ключ или строка")
        if any(type(row.get(k)) is not bool for k in _FLAGS) or (row["full"] and not row["eight"]):
            raise ValueError(f"examples {ticker} - признаки или состав")
        versions = row.get("versions")
        if (not isinstance(versions, dict) or not versions.keys() >= set(NAMES)
                or versions.keys() - _ALLOWED):
            raise ValueError(f"examples {ticker} - набор версий")
        # Архивный s02 из R127 не участвует даже при наличии нового ответа
        signs = [_sign(versions[k], k) for k in NAMES if versions[k] is not None]
        added = extra.get(ticker)
        if added is not None:
            if not isinstance(added, dict) or "value" not in added:
                raise ValueError(f"extra {ticker} - нет value")
            value = added["value"]
            if value is not None:
                direction = _sign(value, "extra")
                if value <= -1:
                    raise ValueError(f"extra {ticker} - изменение должно быть больше -1")
                signs.append(direction)
        if not signs:
            sign, reason = None, "NO_ANSWER"
        elif min(signs) != max(signs):
            sign, reason = None, "DISAGREEMENT"
        else:
            sign, reason = signs[0], "OK"
        result[ticker] = {
            **{k: row[k] for k in _FLAGS},
            "sign": sign,
            "known": len(signs),
            "reason": reason,
        }
    return result
