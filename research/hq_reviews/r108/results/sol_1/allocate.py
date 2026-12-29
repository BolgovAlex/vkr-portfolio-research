"""Лексикографические покупки и ограниченное число подтвержденных продаж."""

from dataclasses import dataclass


MICRO_PER_CENT = 10_000
BUY_UNIT = 10_003
SELL_UNIT = 9_997


@dataclass(frozen=True)
class _Sale:
    value: int
    overall_gain: int
    own_gain: int


def _fields(value, expected, place):
    if value is None:
        raise ValueError(f"UNKNOWN: отсутствует {place}")
    if type(value) is not dict:
        raise ValueError(f"STOP: {place} должен быть словарем")
    if value.keys() - expected:
        raise ValueError(f"STOP: лишние поля в {place}")
    if missing := expected - value.keys():
        raise ValueError(f"UNKNOWN: в {place} отсутствует {min(missing)}")


def _int(value, minimum, place):
    if value is None:
        raise ValueError(f"UNKNOWN: отсутствует {place}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP: недопустимое целое в {place}")
    return value


def _validate(problem, k):
    _int(k, 0, "k")
    _fields(problem, {"nav", "opening", "rows"}, "problem")
    nav = _int(problem["nav"], 1, "nav")
    opening = _int(problem["opening"], 0, "opening")
    rows = problem["rows"]
    if rows is None:
        raise ValueError("UNKNOWN: отсутствует rows")
    if type(rows) is not dict or not rows:
        raise ValueError("STOP: rows должен быть непустым словарем")
    if None in rows:
        raise ValueError("UNKNOWN: rows/key не задан")
    if any(type(key) is not str or not key.strip() for key in rows):
        raise ValueError("STOP: ключи rows должны быть непустыми строками")

    stock = reserve = 0
    for key, row in rows.items():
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


def _unconfirmed(problem):
    """Худшие запасы с нулем покупок и приросты при подтверждении каждой продажи."""
    rows = problem["rows"]
    nav = problem["nav"]
    holdings = {key: row["old"] * row["mark"] * MICRO_PER_CENT for key, row in rows.items()}
    sales = {}
    sale_losses = {}
    for key, row in rows.items():
        if row["sent"] < 0:
            quantity = -row["sent"]
            value = quantity * row["mark"] * MICRO_PER_CENT
            loss = value - quantity * SELL_UNIT * row["limit"]
            sales[key] = _Sale(value, 10 * value - 8 * loss, 10 * value - loss)
            sale_losses[key] = loss
    loss = sum(sale_losses.values())
    individual = {
        key: nav - 10 * value - loss + sale_losses.get(key, 0)
        for key, value in holdings.items()
    }
    return 8 * nav - 10 * sum(holdings.values()), individual, sales


def _rank(sales, measure):
    return sorted(sales, key=lambda key: (-getattr(sales[key], measure), key))


def _required(overall, individual, sales, rank, budget):
    forced = {key for key, slack in individual.items() if slack < 0}
    for key in forced:
        if key not in sales or individual[key] + sales[key].own_gain < 0:
            return None
    if len(forced) > budget:
        return None
    slack = overall + sum(sales[key].overall_gain for key in forced)
    chosen = set(forced)
    for key in rank:
        if slack >= 0 or len(chosen) == budget:
            break
        if key not in forced:
            chosen.add(key)
            slack += sales[key].overall_gain
    if slack < 0:
        return None
    return tuple(sorted(chosen))


def _row_limit(overall, individual, sales, rank, budget, key, sent, value, loss):
    """Границы по строке из точных целых изломов обязательности."""
    overall_rate = 8 * loss + 10 * value
    forced = set()
    events = {}
    upper = sent
    for issue, slack in individual.items():
        rate = loss + 10 * value if issue == key else loss
        sale = sales.get(issue)
        if sale is None:
            upper = min(upper, slack // rate)
            continue
        upper = min(upper, (slack + sale.own_gain) // rate)
        threshold = slack // rate + 1
        if threshold <= 0:
            forced.add(issue)
        else:
            events.setdefault(threshold, []).append(issue)
    if upper == 0:
        return 0
    start = 0
    bounds = sorted(point for point in events if point <= upper)
    for stop in (*bounds, upper + 1):
        spare = budget - len(forced)
        if spare < 0:
            return start - 1
        optional = [issue for issue in rank if issue not in forced][:spare]
        gain = sum(sales[issue].overall_gain for issue in forced) + sum(
            sales[issue].overall_gain for issue in optional
        )
        overall_upper = (overall + gain) // overall_rate
        if overall_upper < stop:
            return max(start - 1, overall_upper)
        forced.update(events.get(stop, ()))
        start = stop
    return upper


def _solve(problem, k, fixed_sales):
    reserve = _validate(problem, k)
    overall, individual, sales = _unconfirmed(problem)
    budget = min(k, len(sales))
    fixed = ()
    if fixed_sales:
        fixed = tuple(sorted(_rank(sales, "value")[:budget]))
        for key in fixed:
            overall += sales[key].overall_gain
            individual[key] += sales[key].own_gain
        sales, budget = {}, 0
    rank = _rank(sales, "overall_gain")
    if _required(overall, individual, sales, rank, budget) is None:
        return dict(status="STOP", required=None, keep=None, buys=None, released=None)

    buys = {}
    spent = 0
    for key, row in sorted(problem["rows"].items()):
        if row["sent"] <= 0:
            continue
        value, unit_reserve, loss = _buy_cost(row)
        retained = _row_limit(overall, individual, sales, rank, budget, key, row["sent"], value, loss)
        if retained == 0:
            continue
        buys[key] = retained
        spent += unit_reserve * retained
        overall -= (8 * loss + 10 * value) * retained
        individual = {issue: slack - loss * retained for issue, slack in individual.items()}
        individual[key] -= 10 * value * retained
    required = fixed if fixed_sales else _required(overall, individual, sales, rank, budget)
    released = reserve - spent
    return dict(status="CUT" if released else "FULL", required=required,
                keep=sum(buys.values()), buys=buys, released=released)


def allocate(problem, k):
    """Максимальные по очереди покупки и минимальные подтверждения для них."""
    return _solve(problem, k, fixed_sales=False)


def baseline(problem, k):
    """Та же очередь при фиксированных крупнейших по отметке продажах."""
    return _solve(problem, k, fixed_sales=True)
