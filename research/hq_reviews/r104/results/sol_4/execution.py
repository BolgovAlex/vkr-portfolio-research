"""Два этапа исполнения учебного пакета R104."""

MICRO_PER_CENT = 10_000
FEE_MICRO_PER_CENT = 3
BUY_MICRO_PER_CENT = MICRO_PER_CENT + FEE_MICRO_PER_CENT
SALE_MICRO_PER_CENT = MICRO_PER_CENT - FEE_MICRO_PER_CENT
PACKAGE_FIELDS = {"submitted", "limits", "reserve"}


def _integer(name, value, minimum=None):
    if value is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError(f"STOP {name} за пределами допустимых целых значений")
    return value


def _pair(name, values):
    if values is None:
        raise ValueError(f"UNKNOWN {name}")
    if type(values) is not tuple or len(values) != 2:
        raise ValueError(f"STOP {name}: ожидается кортеж A, B")
    return values


def _integer_pair(name, values, minimum=None):
    a, b = _pair(name, values)
    return _integer(f"{name}[A]", a, minimum), _integer(f"{name}[B]", b, minimum)


def _prepare(old, target, cash, marks, *, cent_band):
    old = _integer_pair("old", old, 0)
    target = _integer_pair("target", target, 0)
    marks = _integer_pair("marks", marks, 1)
    available = _integer("cash", cash, 0)
    remaining = available
    submitted = []
    limits = []
    for mark, before, desired in zip(marks, old, target, strict=True):
        change = desired - before
        # 10 б.п. = 1/1000 отметки. Округление внутрь одинаково для двух сторон
        distance = 1 if cent_band else mark // 1000
        if change > 0:
            limit = mark + distance
            unit_reserve = limit * BUY_MICRO_PER_CENT
            change = min(change, remaining // unit_reserve)
            remaining -= change * unit_reserve
        else:
            limit = max(1, mark - distance)
        submitted.append(change)
        limits.append(limit if change else 0)
    return {
        "submitted": (submitted[0], submitted[1]),
        "limits": (limits[0], limits[1]),
        "reserve": available - remaining,
    }


def prepare(old, target, cash, marks):
    """Зафиксировать заявки и резерв по лимиту 10 б.п."""
    return _prepare(old, target, cash, marks, cent_band=False)


def prepare_one_cent(old, target, cash, marks):
    """Составить пакет с пределом в один цент для отдельной учебной проверки."""
    return _prepare(old, target, cash, marks, cent_band=True)


def settle(package, prices):
    """Проверить цену на уже заданном лимите и посчитать денежные движения."""
    if package is None:
        raise ValueError("UNKNOWN package")
    if type(package) is not dict or package.keys() != PACKAGE_FIELDS:
        raise ValueError("STOP неверный состав полей package")
    submitted = _integer_pair("submitted", package["submitted"])
    limits = _integer_pair("limits", package["limits"], 0)
    reserve = _integer("reserve", package["reserve"], 0)
    planned_buys = 0
    for quantity, limit in zip(submitted, limits, strict=True):
        if (quantity == 0) != (limit == 0):
            raise ValueError("STOP лимит должен быть нулевым ровно при нулевой подаче")
        planned_buys += max(quantity, 0) * limit
    if planned_buys * BUY_MICRO_PER_CENT != reserve:
        raise ValueError("STOP резерв не совпадает с поданными покупками")

    prices = _pair("prices", prices)
    filled = [0, 0]
    bought_cents = sold_cents = 0
    for index, (quantity, limit, value) in enumerate(zip(submitted, limits, prices, strict=True)):
        if quantity == 0 and value is None:
            continue
        price = _integer(f"prices[{'AB'[index]}]", value, 1)
        if quantity > 0 and price <= limit:
            filled[index] = quantity
            bought_cents += price * quantity
        elif quantity < 0 and price >= limit:
            filled[index] = quantity
            sold_cents -= price * quantity
    return {
        "filled": (filled[0], filled[1]),
        "paid": bought_cents * BUY_MICRO_PER_CENT,
        "sale": sold_cents * SALE_MICRO_PER_CENT,
        "fee": (bought_cents + sold_cents) * FEE_MICRO_PER_CENT,
    }
