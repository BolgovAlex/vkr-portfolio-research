"""Два этапа исполнения учебного пакета R105."""

MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3
BUY_MICRO_PER_CENT = MICRO_PER_CENT + FEE_MICRO_PER_CENT
SALE_MICRO_PER_CENT = MICRO_PER_CENT - FEE_MICRO_PER_CENT
PACKAGE_FIELDS = {"orders", "reserve"}


def _mapping(name, value):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not dict:
        raise ValueError(f"STOP {name} должен быть словарем")
    return value


def _integer(name, value, minimum=None):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP {name} за пределами допустимых целых значений")
    return value


def _keys(name, items):
    if any(type(key) is not str or not key or key != key.strip() for key in items):
        raise ValueError(f"STOP недопустимый ключ в {name}")


def _prepare(old, target, cash, marks, *, cent_band):
    old = _mapping("old", old)
    target = _mapping("target", target)
    marks = _mapping("marks", marks)
    available = _integer("cash", cash, 0)
    _keys("old", old)
    _keys("target", target)

    orders = {}
    remaining = available
    for key in sorted(old.keys() | target.keys()):
        before = _integer(f"old[{key}]", old[key], 1) if key in old else 0
        desired = _integer(f"target[{key}]", target.get(key, 0), 0)
        change = desired - before
        if change == 0:
            continue
        mark = _integer(f"marks[{key}]", marks.get(key), 1)
        distance = 1 if cent_band else mark // 1000
        if change > 0:
            limit = mark + distance
            unit_reserve = limit * BUY_MICRO_PER_CENT
            change = min(change, remaining // unit_reserve)
            remaining -= change * unit_reserve
        else:
            limit = max(1, mark - distance)
        if change:
            orders[key] = (change, limit)
    return {"orders": orders, "reserve": available - remaining}


def prepare(old, target, cash, marks):
    """Зафиксировать заявки и резерв по лимиту 10 б.п."""
    return _prepare(old, target, cash, marks, cent_band=False)


def prepare_one_cent(old, target, cash, marks):
    """Зафиксировать пакет с пределом в один цент для учебного сравнения."""
    return _prepare(old, target, cash, marks, cent_band=True)


def settle(package, prices):
    """Исполнить уже поданные заявки без перераспределения резерва."""
    package = _mapping("package", package)
    if package.keys() != PACKAGE_FIELDS:
        raise ValueError("STOP неверный состав полей package")
    orders = _mapping("orders", package["orders"])
    reserve = _integer("reserve", package["reserve"], 0)
    _keys("orders", orders)
    prices = _mapping("prices", prices)

    lines = []
    planned_reserve = 0
    for key in sorted(orders):
        pair = orders[key]
        if pair is None:
            raise ValueError(f"UNKNOWN orders[{key}]")
        if type(pair) is not tuple or len(pair) != 2:
            raise ValueError(f"STOP orders[{key}] должен быть парой количества и лимита")
        quantity = _integer(f"quantity[{key}]", pair[0])
        limit = _integer(f"limit[{key}]", pair[1], 1)
        if quantity == 0:
            raise ValueError(f"STOP нулевая подача orders[{key}]")
        planned_reserve += max(quantity, 0) * limit * BUY_MICRO_PER_CENT
        lines.append((key, quantity, limit))
    if planned_reserve != reserve:
        raise ValueError("STOP reserve не совпадает с поданными покупками")

    filled = {}
    sales = {}
    bought_cents = sold_cents = 0
    for key, quantity, limit in lines:
        price = _integer(f"prices[{key}]", prices.get(key), 1)
        if quantity > 0 and price <= limit:
            filled[key] = quantity
            bought_cents += price * quantity
        elif quantity < 0 and price >= limit:
            filled[key] = quantity
            proceeds_cents = -price * quantity
            sold_cents += proceeds_cents
            sales[key] = proceeds_cents * SALE_MICRO_PER_CENT
    return {
        "filled": filled,
        "paid": bought_cents * BUY_MICRO_PER_CENT,
        "sales": sales,
        "fee": (bought_cents + sold_cents) * FEE_MICRO_PER_CENT,
    }
