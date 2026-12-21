"""Формат фиксации пакета до получения цен исполнения. Только стандартная библиотека"""
import hashlib
import json

PACKAGE = ("model", "signal", "execution")
TRADE = (*PACKAGE, "security_id")
FIELDS = (*TRADE, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")


def _key(row, names):
    key = tuple(row[n] for n in names)
    if any(not isinstance(v, str) or not v or v != v.strip() for v in key):
        raise ValueError(("empty or invalid field", names, key))
    return key


def unique(rows, names=TRADE):
    result = {}
    for row in rows:
        key = _key(row, names)
        if key in result:
            raise ValueError(("duplicate", key))
        result[key] = row
    return result


def seal(packages, orders):
    """packages задает независимую опись, включая пакеты без подач"""
    result = []
    grouped = {k: [] for k in unique(packages, PACKAGE)}
    if not grouped or len({k[:2] for k in grouped}) != len(grouped):
        raise ValueError("one execution session per expected book and signal")
    for key, row in sorted(unique(orders).items()):
        if key[:3] not in grouped or set(row) != set(FIELDS):
            raise ValueError(("unexpected order", key))
        data = _key(row, FIELDS)
        if int(row["signed_order"]) == 0:
            raise ValueError(("zero submission", key))
        grouped[key[:3]].append(data)
    for k, entries in sorted(grouped.items()):
        raw = json.dumps([k,entries], ensure_ascii=True, separators=(",",":")).encode("ascii")
        result.append(dict(zip(PACKAGE,k), order_count=str(len(entries)),
                           orders_sha256=hashlib.sha256(raw).hexdigest()))
    return result


def verify(packets, orders, **outputs):
    """Сверить фиксированную опись, полные строки подач и ключи зависимых выходов"""
    expected = unique(packets, PACKAGE)
    observed = unique(seal(packets, orders), PACKAGE)
    for k, row in expected.items():
        if observed[k] != row:
            raise ValueError(("order commitment", k))
    keys = unique(orders).keys()
    for name, result in outputs.items():
        current = unique(result).keys()
        if current != keys:
            raise ValueError((name, "missing or extra", sorted(current ^ keys)[0]))
