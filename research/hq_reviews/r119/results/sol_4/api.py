"""Разбиение неполных строгих исходов по наблюдаемым кодам."""

PRICES = ("positive", "quote", "zero", "blank", "absent")
RETURNS = ("numeric", "blank", "letter", "special", "absent")

type Codes = tuple[str, str, bool]


def _integer(raw, field):
    if type(raw) is int:
        return raw
    if isinstance(raw, str) and raw.isascii() and raw.isdigit():
        return int(raw)
    raise ValueError(f"STOP некорректное целое поле {field}")


def checked_cell(row):
    if not isinstance(row, dict):
        raise ValueError("STOP требуется строка gaps")
    price = row.get("end_price")
    ret = row.get("end_ret")
    if price not in PRICES or ret not in RETURNS:
        raise ValueError("STOP неизвестный конечный статус")
    q = _integer(row.get("q"), "q")
    number = _integer(row.get("n"), "n")
    if q not in (0, 1) or number <= 0:
        raise ValueError("STOP q вне 0/1 или неположительный вес")
    if (price == "absent") != (ret == "absent"):
        raise ValueError("STOP коды отсутствия строки должны совпадать")
    if q and (price not in ("positive", "quote") or ret != "numeric"):
        raise ValueError("STOP цепочка q требует оценки на конце и численного RET")
    return (price, ret, bool(q)), number


def _summed(cells):
    total = sum(cells.values())
    inside = cells.get(("positive", "numeric", True), 0)
    end = cells.get(("quote", "numeric", True), 0)
    return {
        "total": total,
        "q_inside": inside,
        "q_end": end,
        "residual": total - inside - end,
        "absent": cells.get(("absent", "absent", False), 0),
    }


def split(rows):
    """Суммировать n по уже выбранным строкам, сохраняя absent внутри residual."""
    if not isinstance(rows, (list, tuple)):
        raise ValueError("STOP требуется список строк gaps")
    cells: dict[Codes, int] = {}
    for row in rows:
        key, weight = checked_cell(row)
        cells[key] = cells.get(key, 0) + weight
    return _summed(cells)
