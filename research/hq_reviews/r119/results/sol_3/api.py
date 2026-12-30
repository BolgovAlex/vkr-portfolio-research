"""Подсчет исходов наблюдения положительной отметки на одном горизонте"""

HORIZONS = (1, 3, 12)


def count(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError(f"INVALID_NONNEGATIVE_COUNT: {value!r}")
    return int(value)


def absence(rows):
    """Суммирует первую найденную отметку, полный NO и правую цензуру"""
    if not isinstance(rows, list):
        raise ValueError("ROWS_MUST_BE_A_LIST")
    result = dict(total=0, returned=0, no=0, censored=0)
    horizon = None
    population = None
    for row in rows:
        if not isinstance(row, dict) or any(
            not isinstance(row.get(field), str) for field in ("target", "horizon", "first", "n")
        ):
            raise ValueError("INVALID_FOLLOW_ROW")
        current_h = count(row["horizon"])
        if row["target"] != "price" or current_h not in HORIZONS:
            raise ValueError("INVALID_PRICE_TARGET_OR_HORIZON")
        current_population = row.get("years"), row.get("population")
        if horizon is None:
            horizon = current_h
            population = current_population
        if current_h != horizon or current_population != population:
            raise ValueError("MIXED_PRICE_FOLLOW_GROUP")

        first = row["first"]
        if first == "NO":
            category = "no"
        elif first == "CENSORED":
            category = "censored"
        elif 1 <= count(first) <= horizon:
            category = "returned"
        else:
            raise ValueError(f"FIRST_OUTSIDE_HORIZON: {first}")
        n = count(row["n"])
        result[category] += n
        result["total"] += n
    return result
