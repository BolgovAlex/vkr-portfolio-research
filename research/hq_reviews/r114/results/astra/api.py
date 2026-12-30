"""Доступность исторических пар для сигнала по месячным численностям R114"""


def month_id(month):
    if (not isinstance(month, str) or len(month) != 7 or month[4] != "-"
            or not month.isascii() or not month[:4].isdigit() or not month[5:].isdigit()
            or month[:4] == "0000" or not 1 <= int(month[5:]) <= 12):
        raise ValueError("month must be YYYY-MM")
    return 12*int(month[:4]) + int(month[5:]) - 1


def count(value):
    if not isinstance(value, str):
        raise ValueError("expected CSV text")
    if value == "":
        return None
    if not value.isascii() or not value.isdigit():
        raise ValueError("expected a nonnegative integer")
    return int(value)


def counts(row, mode):
    try:
        f, y, left = (count(row[mode+"_"+field]) for field in ("features", "label", "left"))
    except KeyError as error:
        raise ValueError("missing column") from error
    known = [v for v in (f, y, left) if v is not None]
    if known != sorted(known, reverse=True):
        raise ValueError("expected features >= label >= left")
    return f, y, left


def training(month, rows, mode):
    """Пары относятся к составу на s. Читаются только счетчики от t−61 до t−2"""
    target = month_id(month)
    if mode not in ("p", "q") or isinstance(rows, (dict, str, bytes)):
        raise ValueError("invalid mode or rows")
    try:
        source = iter(rows)
    except TypeError as error:
        raise ValueError("expected chronological rows") from error
    previous = None
    window = []
    for row in source:
        if not isinstance(row, dict) or "month" not in row:
            raise ValueError("expected a CSV row with month")
        s = month_id(row["month"])
        if previous is not None and s <= previous:
            raise ValueError("repeated or unordered month")
        previous = s
        if s > target-2:
            break
        if s >= target-61:
            window.append(counts(row, mode))

    result: dict[str, str | int | None] = dict(status="UNKNOWN", features=None, labels=None, left=None, minimum=None)
    # При строгом порядке ровно 60 разных месяцев в этих границах исключают разрыв
    if len(window) != 60:
        return result
    for name, values in zip(("features", "labels", "left"), zip(*window), strict=True):
        if None not in values:
            result[name] = sum(values)
            if name == "labels":
                result["minimum"] = min(values)
    if None not in result.values():
        result["status"] = "OK"
    return result
