"""Последняя общая дата подтвержденных префиксов на календаре R82."""

# Торговые даты из закрепленного R82 shared/calendar.csv, отдельно по стартам
MONTH_DAYS = {
    "2019": (
        "02 03 04 07 08 09 10 11 14 15 16 17 18 22 23 24 25 28 29 30 31",
        "01 04 05 06 07 08 11 12 13 14 15 19 20 21 22 25 26 27 28",
        "01 04 05 06 07 08 11 12 13 14 15 18 19 20 21 22 25 26 27 28 29",
        "01 02 03 04 05 08 09 10 11 12 15 16 17 18 22 23 24 25 26 29 30",
        "01 02 03 06 07 08 09 10 13 14 15 16 17 20 21 22 23 24 28 29 30 31",
        "03 04 05 06 07 10 11 12 13 14 17 18 19 20 21 24 25 26 27 28",
        "01 02 03 05 08 09 10 11 12 15 16 17 18 19 22 23 24 25 26 29 30 31",
        "01 02 05 06 07 08 09 12 13 14 15 16 19 20 21 22 23 26 27 28 29 30",
        "03 04 05 06 09 10 11 12 13 16 17 18 19 20 23 24 25 26 27 30",
        "01 02 03 04 07 08 09 10 11 14 15 16 17 18 21 22 23 24 25 28 29 30 31",
        "01 04 05 06 07 08 11 12 13 14 15 18 19 20 21 22 25 26 27 29",
        "02 03 04 05 06 09 10 11 12 13 16 17 18 19 20 23 24 26 27 30 31",
    ),
    "2021": (
        "04 05 06 07 08 11 12 13 14 15 19 20 21 22 25 26 27 28 29",
        "01 02 03 04 05 08 09 10 11 12 16 17 18 19 22 23 24 25 26",
        "01 02 03 04 05 08 09 10 11 12 15 16 17 18 19 22 23 24 25 26 29 30 31",
        "01 05 06 07 08 09 12 13 14 15 16 19 20 21 22 23 26 27 28 29 30",
        "03 04 05 06 07 10 11 12 13 14 17 18 19 20 21 24 25 26 27 28",
        "01 02 03 04 07 08 09 10 11 14 15 16 17 18 21 22 23 24 25 28 29 30",
        "01 02 06 07 08 09 12 13 14 15 16 19 20 21 22 23 26 27 28 29 30",
        "02 03 04 05 06 09 10 11 12 13 16 17 18 19 20 23 24 25 26 27 30 31",
        "01 02 03 07 08 09 10 13 14 15 16 17 20 21 22 23 24 27 28 29 30",
        "01 04 05 06 07 08 11 12 13 14 15 18 19 20 21 22 25 26 27 28 29",
        "01 02 03 04 05 08 09 10 11 12 15 16 17 18 19 22 23 24 26 29 30",
        "01 02 03 06 07 08 09 10 13 14 15 16 17 20 21 22 23 27 28 29 30 31",
    ),
}
CALENDARS = {
    year: (f"{int(year) - 1}-12-31",) + tuple(
        f"{year}-{month:02d}-{day}"
        for month, line in enumerate(months, start=1) for day in line.split()
    )
    for year, months in MONTH_DAYS.items()
}
MODELS = ("H", "B", "M")
PAIR_KEYS = ("H-B", "H-M", "B-M")


def _length(rows, calendar, model):
    if not isinstance(rows, list) or not rows or len(rows) > len(calendar):
        raise ValueError(f"{model}: invalid history length")
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or row.get("date") != calendar[i]:
            raise ValueError(f"{model}/{calendar[i]}: date is not the next session")
        status = row.get("status")
        if "nav_micro" not in row:
            raise ValueError(f"{model}/{calendar[i]}: missing NAV field")
        value = row["nav_micro"]
        if status == "OK":
            if type(value) is not int or value <= 0:
                raise ValueError(f"{model}/{calendar[i]}: successful row needs positive integer NAV")
        elif status in ("STOP", "UNKNOWN"):
            if i == 0 or i != len(rows) - 1 or value is not None:
                raise ValueError(f"{model}/{calendar[i]}: invalid break or continuation after it")
            return i
        else:
            raise ValueError(f"{model}/{calendar[i]}: invalid status")
    return len(rows)


def common_prefix(paths):
    """Проверить структуру трех историй и вернуть длины их общих префиксов."""
    if not isinstance(paths, dict) or paths.keys() != set(MODELS):
        raise ValueError("expected H, B and M histories")
    first = paths["H"]
    if not isinstance(first, list) or not first or not isinstance(first[0], dict):
        raise ValueError("missing initial H observation")
    start = first[0].get("date")
    calendar = next((days for days in CALENDARS.values() if days[0] == start), None)
    if calendar is None:
        raise ValueError("initial observation outside the accepted starts")
    lengths = {model: _length(paths[model], calendar, model) for model in MODELS}
    result = {}
    for key in (*PAIR_KEYS, "H-B-M"):
        transitions = min(lengths[model] for model in key.split("-")) - 1
        result[key] = {"last_date": calendar[transitions], "transitions": transitions}
    return result
