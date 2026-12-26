"""Дневной источник и условные исполнения по контракту R49"""

from copy import deepcopy
from typing import NoReturn

SCOPE = "SYNTHETIC_ONLY"
CASES = ("BUY_ONLY", "MARK", "NONE", "SELL_ONLY", "TOUCH")
MODELS = ("H", "B", "M")
LAST_DAY = 4
MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3


def _fail(key, reason) -> NoReturn:
    raise ValueError(f"{key} [{reason}]")


def _mapping(value, key):
    if not isinstance(value, dict):
        _fail(key, "ожидался словарь")
    return value


def _integer(value, key, *, minimum=None):
    if type(value) is not int or (minimum is not None and value < minimum):
        _fail(key, "целое значение вне допустимых границ")
    return value


def _security_keys(seed, field):
    ids = seed.get(field)
    if not isinstance(ids, list) or not ids or any(not isinstance(sid, str) or not sid for sid in ids):
        _fail(f"seed.{field}", "не задан список выпусков")
    unique = set(ids)
    if len(unique) != len(ids):
        _fail(f"seed.{field}", "повтор выпусков")
    return unique


def _check_keys(record, expected, key):
    missing = expected.difference(record)
    if missing:
        _fail(f"{key}.{min(missing)}", "отсутствует запись")
    extra = record.keys() - expected
    if extra:
        _fail(f"{key}.{min(extra, key=str)}", "выпуск вне заданного состава")


def _day_record(day, case, t, price_keys, event_keys):
    key = f"day.{case}.D{t}"
    day = _mapping(day, key)
    if day.get("scope") != SCOPE or day.get("case") != case or type(day.get("t")) is not int or day.get("t") != t:
        _fail(key, "область или ключ дня не совпадает с запросом")

    marks = _mapping(day.get("marks"), f"{key}.marks")
    _check_keys(marks, price_keys, f"{key}.marks")
    for sid, value in marks.items():
        _integer(value, f"{key}.marks.{sid}", minimum=1)

    coverage = _mapping(day.get("coverage"), f"{key}.coverage")
    _check_keys(coverage, event_keys, f"{key}.coverage")
    ex = _mapping(day.get("ex"), f"{key}.ex")
    event_sids = set()
    for sid, count in coverage.items():
        count = _integer(count, f"{key}.coverage.{sid}", minimum=0)
        if count > 1:
            _fail(f"{key}.coverage.{sid}", "число событий не совпадает с записями ex")
        if count:
            event_sids.add(sid)
    _check_keys(ex, event_sids, f"{key}.ex")
    for sid, event in ex.items():
        event_key = f"{key}.ex.{sid}"
        event = _mapping(event, event_key)
        if not isinstance(event.get("origin"), str) or not event["origin"]:
            _fail(f"{event_key}.origin", "не задано происхождение")
        _integer(event.get("rate"), f"{event_key}.rate", minimum=0)
        if "due" not in event:
            _fail(f"{event_key}.due", "не задан срок")
        due = event["due"]
        if due is not None and _integer(due, f"{event_key}.due", minimum=t) > LAST_DAY:
            _fail(f"{event_key}.due", "срок вне окна указывают как null")
    return deepcopy(day)


def _orders(book, model, price_keys):
    key = f"seed.books.{model}"
    book = _mapping(book, key)
    positions = _mapping(book.get("positions"), f"{key}.positions")
    orders = {}
    required_reserve = 0

    for sid, position in positions.items():
        position_key = f"{key}.positions.{sid}"
        position = _mapping(position, position_key)
        change = _integer(position.get("change"), f"{position_key}.change")
        held = _integer(position.get("held"), f"{position_key}.held", minimum=0)
        if (held or change) and sid not in price_keys:
            _fail(position_key, "для позиции или заявки нет требуемой цены")
        if change == 0:
            continue
        limit = _integer(position.get("limit_cents"), f"{position_key}.limit_cents", minimum=1)
        if change > 0:
            required_reserve += change * limit * (MICRO_PER_CENT + FEE_MICRO_PER_CENT)
        orders[sid] = (held, change, limit)

    reserve = _integer(book.get("reserve"), f"{key}.reserve", minimum=0)
    cash = _integer(book.get("cash"), f"{key}.cash", minimum=0)
    if reserve != required_reserve:
        _fail(f"{key}.reserve", "резерв не равен полной стоимости покупок по лимиту с комиссией")
    if cash < reserve:
        _fail(f"{key}.cash", "начальной кассы недостаточно для резерва")
    return orders


def _deals(orders, marks):
    fills, reasons = {}, {}
    debit = proceeds = fees = 0
    for sid, (held, change, limit) in sorted(orders.items()):
        price = marks[sid]
        if change < 0 and -change > held:
            fills[sid] = 0
            reasons[sid] = "INSUFFICIENT_HOLDING"
            continue
        if (change > 0 and price > limit) or (change < 0 and price < limit):
            fills[sid] = 0
            reasons[sid] = "LIMIT_PRICE"
            continue

        quantity = abs(change)
        gross = quantity * price * MICRO_PER_CENT
        fee = quantity * price * FEE_MICRO_PER_CENT
        fills[sid] = change
        reasons[sid] = "FILLED"
        fees += fee
        if change > 0:
            debit += gross + fee
        else:
            proceeds += gross - fee
    return {"scope": SCOPE, "fills": fills, "reasons": reasons, "debit": debit, "proceeds": proceeds, "fees": fees}


def market(seed, case, t, load_day, mode):
    """Проверить и вернуть один условный день со сделками только в D0"""
    closed = {"scope": SCOPE, "market": "NOT_GRANTED", "submission": "STOP"}
    if mode == "STRICT":
        return {**closed, "status": "STOP", "reason": "FE_NONSESSION", "reads": 0}
    if mode != "NEXT_CLOSE":
        _fail("mode", "режим не поддерживается")
    if case not in CASES:
        _fail("case", f"неизвестный сценарий {case!r}")
    if _integer(t, "t", minimum=0) > LAST_DAY:
        _fail("t", "день вне окна D0-D4")
    if not callable(load_day):
        _fail("load_day", "не задан дневной источник")

    seed = _mapping(seed, "seed")
    if seed.get("scope") != SCOPE:
        _fail("seed.scope", "допустим только искусственный источник")
    price_keys = _security_keys(seed, "price_keys")
    event_keys = _security_keys(seed, "event_keys")
    if price_keys - event_keys:
        _fail("seed.price_keys", "цены заданы для выпуска вне охвата событий")
    books = _mapping(seed.get("books"), "seed.books")
    if books.keys() != set(MODELS):
        _fail("seed.books", "ожидались книги H, B и M")
    orders = {model: _orders(books[model], model, price_keys) if t == 0 else {} for model in MODELS}

    try:
        source_day = load_day(case, t)
    except LookupError as exc:
        raise ValueError(f"day.{case}.D{t} [отсутствует запись]") from exc
    day = _day_record(source_day, case, t, price_keys, event_keys)
    deals = {model: _deals(orders[model], day["marks"]) for model in MODELS}
    return {**closed, "status": "OK", "reads": 1, "day": day, "deals": deals}
