"""Потоковая проверка датированных историй AAPL и CBE на R125"""

import sys
from collections import Counter, deque
from pathlib import Path

from api import trail, window_pairs


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import pairs


CBE = "CBE-201211"
CBE_SIGNALS = ("2012-11-30", "2012-12-31", "2013-01-31", "2013-02-28")
TARGET_START = "1995-01-31"


def index_pairs(start, rows):
    indexed = {}
    for row in rows:
        ticker = row.get("ticker")
        if not isinstance(ticker, str) or not ticker or ticker in indexed:
            raise ValueError(f"Нет метки или повтор ключа в блоке {start}")
        indexed[ticker] = row
    return indexed


def public_status(item):
    """Поля, разрешенные к публикации для одной архивной метки"""
    row = item["row"]
    return {
        "start": item["start"],
        "end": item["end"],
        "ticker": item["ticker"],
        "status": item["status"],
        "start_seen": None if row is None else row["start_seen"],
        "end_status": None if row is None else row["end_status"],
        "crossing": None if row is None else row["crossing"],
        "new_factor_status": "UNKNOWN" if row is None or row["factor"] is None else "KNOWN",
        "s03_endpoint_field_status": "UNKNOWN" if row is None or row["endpoint"] is None else "KNOWN",
    }


def window_counts(history):
    rows = [item["row"] for item in history if item["status"] == "PRESENT"]
    end_states = Counter(row["end_status"] for row in rows)
    return {
        "present": len(rows),
        "outside_at_start": len(history) - len(rows),
        "start_seen": sum(row["start_seen"] for row in rows),
        "end_seen": end_states["SEEN"],
        "end_no_close": end_states["NO_CLOSE"],
        "end_outside": end_states["OUTSIDE"],
        "crossing": sum(row["crossing"] for row in rows),
        "new_factor_known": sum(row["factor"] is not None for row in rows),
    }


def cbe_window(asof, prefix, by_start, events):
    history = trail(asof, prefix, by_start, CBE)
    current = public_status(history[-1])
    own_states = sorted({(event["day"], event["state"]) for event in events if event["ticker"] == CBE})
    return dict(
        asof=asof,
        **current,
        window_present=sum(item["status"] == "PRESENT" for item in history),
        window_crossing=sum(item["row"]["crossing"] for item in history if item["row"] is not None),
        latest_pair_events=" | ".join(f"{day} {state}" for day, state in own_states) or "UNKNOWN",
    )


def pair_timing(signals, containing, end, calendar, windows):
    first_index = signals.index(containing[0])
    last_index = signals.index(containing[-1])
    if last_index + 1 == len(signals) or containing != signals[first_index:last_index + 1]:
        raise ValueError("Не получены обе границы включения пары 31.01.1995")
    first = windows[first_index]
    last = windows[last_index]
    return {
        "start": TARGET_START,
        "end": end,
        "first_calendar_eligible": calendar[calendar.index(end) + 1],
        "first_tested_signal": first["asof"],
        "first_window_first_start": first["first_start"],
        "first_window_last_start": first["last_start"],
        "first_window_last_end": first["last_end"],
        "last_tested_signal": last["asof"],
        "last_window_first_start": last["first_start"],
        "last_window_last_start": last["last_start"],
        "last_window_last_end": last["last_end"],
        "excluded_after_window": signals[last_index + 1],
        "tested_windows": len(containing),
    }


def live_prefix(root, asof, ticker):
    calendar = pairs.tape.dates(asof)
    expected = window_pairs(asof, calendar)
    by_start = {}
    for (start, end), block in zip(expected, pairs.blocks(asof, root, only_window=True), strict=True):
        if block[:2] != (start, end):
            raise ValueError("Расхождение календаря ограниченного чтения")
        by_start[start] = index_pairs(start, block[2])
    return trail(asof, calendar, by_start, ticker), by_start


def check_first_window(root, history):
    prefix_history, by_start = live_prefix(root, pairs.FIRST, "AAPL")
    if prefix_history != history:
        raise ValueError("Первое окно расходится при запрете более поздних блоков")

    calendar = pairs.tape.dates(pairs.FIRST)
    previous = calendar[-2]
    # Число стартов сохраняется, строка блока t-1 не читается
    first = prefix_history[0]["start"]
    invalid = {start: rows for start, rows in by_start.items() if start != first} | {previous: {}}
    try:
        trail(pairs.FIRST, calendar, invalid, "AAPL")
    except ValueError:
        pass
    else:
        raise ValueError("Старт предыдущего месяца ошибочно допущен")
    return {
        "asof": pairs.FIRST,
        "tested_starts": len(by_start),
        "last_read_start": prefix_history[-1]["start"],
        "last_read_end": prefix_history[-1]["end"],
        "same_full_trail": True,
        "rejected_t_minus_1_start": previous,
    }


def public_s03_example(item):
    row = item["row"]
    if (
        row is None or not row["start_seen"] or row["end_status"] != "SEEN" or row["crossing"]
        or row["sessions"] != 21 or row["endpoint"] is None
    ):
        raise ValueError("Первый пример AAPL перестал удовлетворять допуску точного месяца S03")
    end, base, _ = next(pairs.tape.months([item["end"]]))
    public_row = next(entry for entry in base if entry["ticker"] == "AAPL")
    if end != item["end"] or not public_row["observed"] or public_row["values"]["momentum_21"] != row["endpoint"]:
        raise ValueError("Публичное поле S03 расходится с привязкой к паре")
    return {
        "start": item["start"],
        "end": end,
        "ticker": "AAPL",
        "sessions": row["sessions"],
        "s03_change": public_row["values"]["momentum_21"],
        "new_factor_status": public_status(item)["new_factor_status"],
        "new_start_source_excluded": row["left"] == "EXCLUDED",
    }


def calculate(root):
    signals = pairs.signals()
    calendar = pairs.tape.dates(pairs.LAST)
    positions = {day: index for index, day in enumerate(calendar)}
    first_start = positions[signals[0]] - 61
    queue = deque(maxlen=60)
    windows = []
    case_rows = []
    containing = []
    first_aapl = []
    target_end = None

    blocks = 0
    for blocks, (start, end, rows, events) in enumerate(pairs.blocks(pairs.LAST, root), start=1):
        offset = first_start + blocks - 1
        if calendar[offset:offset + 2] != [start, end]:
            raise ValueError("Месячный блок вне календаря потока")
        queue.append((start, index_pairs(start, rows)))
        if start == TARGET_START:
            target_end = end
        if len(queue) < 60:
            continue
        if len(windows) >= len(signals):
            raise ValueError("Получен лишний блок после последнего сигнала")
        asof = signals[len(windows)]
        prefix = calendar[:positions[asof] + 1]
        by_start = dict(queue)
        history = trail(asof, prefix, by_start, "AAPL")
        if asof == pairs.FIRST:
            first_aapl = history
        if asof in CBE_SIGNALS:
            case_rows.append(cbe_window(asof, prefix, by_start, events))
        if TARGET_START in by_start:
            containing.append(asof)
        windows.append(dict(
            asof=asof, first_start=history[0]["start"], last_start=history[-1]["start"],
            last_end=history[-1]["end"], window_pairs=len(history), **window_counts(history),
        ))

    if len(windows) != 300 or blocks != 359 or not containing or target_end is None:
        raise ValueError("Неполная сетка R125")
    if tuple(row["asof"] for row in case_rows) != CBE_SIGNALS:
        raise ValueError("Неполный пример CBE")
    return {
        "windows": windows,
        "first_aapl": [dict(asof=pairs.FIRST, **public_status(item)) for item in first_aapl],
        "cbe": case_rows,
        "pair_timing": pair_timing(signals, containing, target_end, calendar, windows),
        "prefix_check": check_first_window(root, first_aapl),
        "s03_example": public_s03_example(first_aapl[0]),
        "blocks": blocks,
    }
