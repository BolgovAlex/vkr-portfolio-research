"""Применение окна на опубликованных месячных срезах R124"""

from collections import Counter
from itertools import groupby

from api import FIELDS, observation, series, tape, window


FIRST_SIGNAL = "1996-12-31"
LAST_SIGNAL = "2021-11-30"
EXAMPLE_DAY = "1991-11-29"
PATCH_FIELDS = ("relative_volume_20", "parkinson_21_annualized", "atr_14_pct")
WATCHED = ("AAPL", "MBI", "HUM")
STATES = ("FULL", "PARTIAL", "EMPTY", "OUTSIDE")


def select_rows(day, base):
    current = {}
    seen = set()
    for row in base:
        ticker = row["ticker"]
        if row["day"] != day or not isinstance(ticker, str) or not ticker or ticker in seen:
            raise ValueError(f"Неверный или повторный ключ состава {day} {ticker}")
        seen.add(ticker)
        if ticker in WATCHED:
            current[ticker] = row
    return current


def targeted_aapl(base, extra):
    """Раскрыть три заранее указанных значения одной исходной строки"""
    candidates = [row for row in extra if row["day"] == EXAMPLE_DAY and row["ticker"] == "AAPL"]
    by_source = {row["source"]: row for row in candidates}
    if "early" not in by_source or "AAPL" not in base:
        raise ValueError("Нет исходной строки или раннего дополнения AAPL")
    if len(by_source) != len(candidates) or len({row["id"] for row in candidates}) != 1:
        raise ValueError("Повтор источника или несовпадение свидетельств по AAPL")
    original = base["AAPL"]
    patch = {field: by_source["early"]["values"][field] for field in PATCH_FIELDS}
    if any(value is None or original["values"][field] is not None for field, value in patch.items()):
        raise ValueError("Пример AAPL должен раскрывать три исходных пропуска")
    after = dict(original, values=original["values"] | patch)
    return base | {"AAPL": after}, patch


def history_slice(days, cache, ticker):
    return {day: ({ticker: cache[day][ticker]} if ticker in cache[day] else {}) for day in days}


def period_rows(history):
    for state, group in groupby(history, key=lambda row: row["state"]):
        rows = list(group)
        yield {
            "ticker": rows[0]["ticker"],
            "first_day": rows[0]["day"],
            "last_day": rows[-1]["day"],
            "state": state,
            "months": len(rows),
        }


def reentry(history):
    periods = [list(group) for _, group in groupby(history, key=lambda row: row["state"] == "OUTSIDE")]
    for before, gap, after in zip(periods, periods[1:], periods[2:]):
        if gap[0]["state"] == "OUTSIDE":
            return {
                "ticker": before[-1]["ticker"],
                "last_seen": before[-1]["day"],
                "last_seen_state": before[-1]["state"],
                "first_outside": gap[0]["day"],
                "last_outside": gap[-1]["day"],
                "outside_months": len(gap),
                "returned": after[0]["day"],
                "returned_state": after[0]["state"],
                "missing_fields_at_return": [field for field, value in after[0]["values"].items() if value is None],
            }
    raise ValueError("В выбранной истории нет подтвержденного возвращения")


def calculate(days, shared):
    """Читать каждый нужный блок один раз и рассчитывать сигнал на его префиксе"""
    if FIRST_SIGNAL not in days:
        raise ValueError("Нет первого сигнала R124")
    first = days.index(FIRST_SIGNAL)
    first_window = window(days[: first + 1], FIRST_SIGNAL)
    start = days.index(first_window[0])
    if first_window[0] != EXAMPLE_DAY:
        raise ValueError("Первое окно расходится с датой закрепленного примера")
    consumed = days[start:]
    cache = {}
    windows = []
    entered = []
    first_history = {}
    patched = {}
    patch = {}
    last_window = []
    for index, (expected, (day, base, extra)) in enumerate(
        zip(consumed, tape.months(consumed, shared), strict=True), start=start
    ):
        if expected != day:
            raise ValueError(f"Получен месячный срез {day}, ожидался {expected}")
        current = select_rows(day, base)
        cache[day] = current
        if day == EXAMPLE_DAY:
            patched, patch = targeted_aapl(current, extra)
        if index < first:
            continue
        last_window = window(days[: index + 1], day)
        aapl_rows = history_slice(last_window, cache, "AAPL")
        aapl = series(last_window, aapl_rows, "AAPL")
        mbi = series(last_window, history_slice(last_window, cache, "MBI"), "MBI")
        changed_input = {EXAMPLE_DAY: {"AAPL": patched["AAPL"]}} if EXAMPLE_DAY in aapl_rows else {}
        modified = series(last_window, aapl_rows | changed_input, "AAPL")
        if day == FIRST_SIGNAL:
            hum = series(last_window, history_slice(last_window, cache, "HUM"), "HUM")
            first_history = {"AAPL": aapl, "MBI": mbi, "HUM": hum}
            previous_day = days[index - 1]
            entered = [
                observation(previous_day, "MBI", cache[previous_day].get("MBI")),
                observation(day, "MBI", current.get("MBI")),
            ]
        row = dict(asof=day, first_day=last_window[0], last_day=last_window[-1], months=len(last_window))
        for label, history in (("aapl", aapl), ("mbi", mbi), ("aapl_with_early", modified)):
            counts = Counter(item["state"] for item in history)
            row.update({f"{label}_{state.lower()}": counts[state] for state in STATES})
        row["aapl_changed_rows"] = sum(old != new for old, new in zip(aapl, modified, strict=True))
        windows.append(row)

    feature_days = consumed[: consumed.index(last_window[-1]) + 1]
    periods = [
        row
        for ticker in ("AAPL", "MBI")
        for row in period_rows(observation(day, ticker, cache[day].get(ticker)) for day in feature_days)
    ]
    return {
        "windows": windows,
        "first_history": first_history,
        "mbi_entry": entered,
        "aapl_patch": patch,
        "hum_reentry": reentry(first_history["HUM"]),
        "feature_days": feature_days,
        "month_blocks": len(cache),
        "periods": periods,
    }
