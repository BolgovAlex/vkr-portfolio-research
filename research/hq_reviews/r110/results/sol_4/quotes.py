"""Проверка отметки Q и острые границы наличия следующей цены."""

Q_FIELDS = {"kind", "key", "month", "published", "rev", "ticker", "eligible", "price",
            "mode", "num", "den", "cash", "complete"}


def price(row: dict[str, object] | None) -> int | None:
    """Вернуть положительные центы из уже выбранной версии Q."""
    if row is None:
        return None
    if not isinstance(row, dict) or not Q_FIELDS <= row.keys() or row.get("kind") != "Q":
        raise ValueError("STOP требуется типизированная запись Q")
    key, ticker = row["key"], row["ticker"]
    if not isinstance(key, str) or not key or not isinstance(ticker, str):
        raise ValueError("STOP повреждены текстовые поля Q")
    month, published, rev, eligible = (row[name] for name in ("month", "published", "rev", "eligible"))
    if (type(month) is not int or type(published) is not int or type(rev) is not int or type(eligible) is not int
            or not 0 <= month <= 599 or published < month or rev < 1 or eligible not in (0, 1)):
        raise ValueError("STOP повреждены дата, версия или допуск Q")
    if any(row[name] is not None for name in ("mode", "num", "den", "cash", "complete")):
        raise ValueError("STOP в Q присутствуют поля события")
    cents = row["price"]
    if cents is None:
        return None
    if type(cents) is not int:
        raise ValueError("STOP PRC должен быть целым числом центов")
    return cents if cents > 0 else None


def bounds(f: int | None, k: int | None, no_next: int | None,
           c: int | None, j: int | None = None) -> tuple[int, int] | None:
    """Границы числа положительных следующих цен в группе C внутри F."""
    for name, count in (("f", f), ("k", k), ("no_next", no_next), ("c", c), ("j", j)):
        if count is not None and (type(count) is not int or count < 0):
            raise ValueError(f"STOP недопустимая мощность {name}")
    if f is None or k is None or no_next is None or c is None:
        return None
    p = f - no_next
    if not 0 <= k <= p or c > f:
        raise ValueError("STOP несовместимые мощности F, P, K, C")
    if j is None:
        return max(0, c - no_next), min(c, p)
    if not max(0, c - (f - k)) <= j <= min(c, k):
        raise ValueError("STOP несовместимое пересечение C и K")
    return max(j, c - no_next), min(c, j + p - k)
