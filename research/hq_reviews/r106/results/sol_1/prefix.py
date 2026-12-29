"""Максимальный целый префикс покупок для условий I и II."""

MICRO_PER_CENT = 10_000
BUY_UNIT = 10_003
SELL_UNIT = 9_997


def _fields(value, keys, place):
    if value is None:
        raise ValueError(f"UNKNOWN: отсутствует {place}")
    if type(value) is not dict:
        raise ValueError(f"STOP: {place} должен быть словарем")
    if value.keys() - keys:
        raise ValueError(f"STOP: лишние поля в {place}")
    if missing := keys - value.keys():
        raise ValueError(f"UNKNOWN: в {place} отсутствует {min(missing)}")


def _int(value, minimum, place):
    if value is None:
        raise ValueError(f"UNKNOWN: отсутствует {place}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP: недопустимое целое в {place}")
    return value


def _validate(problem, mode):
    if mode is None:
        raise ValueError("UNKNOWN: отсутствует mode")
    if type(mode) is not str or mode not in ("I", "II"):
        raise ValueError("STOP: mode должен быть I или II")
    _fields(problem, {"nav", "opening", "rows"}, "problem")
    nav = _int(problem["nav"], 1, "nav")
    opening = _int(problem["opening"], 0, "opening")
    rows = problem["rows"]
    if rows is None:
        raise ValueError("UNKNOWN: отсутствует rows")
    if type(rows) is not dict or not rows:
        raise ValueError("STOP: rows должен быть непустым словарем")

    stock = reserve = 0
    for key, row in rows.items():
        if type(key) is not str or not key:
            raise ValueError("STOP: ключи rows должны быть непустыми строками")
        _fields(row, {"old", "mark", "sent", "limit"}, key)
        old = _int(row["old"], 0, f"{key}.old")
        mark = _int(row["mark"], 1, f"{key}.mark")
        sent = _int(row["sent"], None, f"{key}.sent")
        if sent < -old:
            raise ValueError(f"STOP: {key} продажа больше остатка")
        stock += old * mark * MICRO_PER_CENT
        if sent == 0:
            if row["limit"] is not None:
                raise ValueError(f"STOP: {key} лимит при нулевой подаче")
            continue
        limit = _int(row["limit"], 1, f"{key}.limit")
        if sent > 0:
            if limit < mark:
                raise ValueError(f"STOP: {key} лимит покупки ниже отметки")
            reserve += sent * BUY_UNIT * limit
        elif limit > mark:
            raise ValueError(f"STOP: {key} лимит продажи выше отметки")
    if nav != opening + stock:
        raise ValueError("STOP: nav не равен кассе плюс старым позициям")
    if reserve > opening:
        raise ValueError("STOP: полный резерв покупок больше кассы")
    return reserve


def _buy_cost(row):
    """Отметка, резерв и потеря NAV на одну покупаемую акцию."""
    value = MICRO_PER_CENT * row["mark"]
    reserve = BUY_UNIT * row["limit"]
    return value, reserve, reserve - value


def _base(problem, mode):
    """Точные худшие запасы при нулевом префиксе."""
    rows = problem["rows"]
    nav = problem["nav"]
    holdings = {key: row["old"] * row["mark"] * MICRO_PER_CENT for key, row in rows.items()}
    sales = {
        key: (-row["sent"] * row["mark"] * MICRO_PER_CENT, -row["sent"] * SELL_UNIT * row["limit"])
        for key, row in rows.items() if row["sent"] < 0
    }
    loss = sum(value - net for value, net in sales.values())
    s80 = 8 * nav - 10 * sum(holdings.values())
    if mode == "II":
        s80 += 10 * sum(value for value, _ in sales.values()) - 8 * loss
    individual = {}
    for key, holding in holdings.items():
        value, net = sales.get(key, (0, 0))
        own_adjustment = 10 * value if mode == "II" else value - net
        individual[key] = nav - 10 * holding - loss + own_adjustment
    return s80, individual


def prefix(problem, mode):
    """Сохраняет максимально длинную очередь покупок с обеими гарантиями."""
    reserve = _validate(problem, mode)
    s80, individual = _base(problem, mode)
    least = min(individual.values())
    if s80 < 0 or least < 0:
        return {"status": "STOP", "keep": None, "buys": None, "released": None}

    rows = problem["rows"]
    buys = {}
    keep = spent = loss_so_far = 0
    for key, row in sorted(rows.items()):
        sent = row["sent"]
        if sent <= 0:
            continue
        value, unit_reserve, loss = _buy_cost(row)
        retained = min(
            sent,
            s80 // (8 * loss + 10 * value),
            (least - loss_so_far) // loss,
            (individual[key] - loss_so_far) // (loss + 10 * value),
        )
        if retained:
            buys[key] = retained
            keep += retained
            spent += unit_reserve * retained
            loss_so_far += loss * retained
            s80 -= (8 * loss + 10 * value) * retained
            least = min(least, individual[key] - 10 * value * retained)
        if retained < sent:
            return {"status": "CUT", "keep": keep, "buys": buys, "released": reserve - spent}
    return {"status": "FULL", "keep": keep, "buys": buys, "released": 0}
