"""Полные окна, годовой календарь и эффект отсечения начала в R126"""

from itertools import groupby

from api import window
from query import FIELDS, decision, decision_view, feed, final_state, snapshots


CUTOFF = "1997-01-01"
PRIMARY = "AAPL"


def holding_calendar(sessions, initial, end):
    """Разбить (initial, end] по календарным годам без повторной стартовой отметки"""
    if any(b <= a for a, b in zip(sessions, sessions[1:])):
        raise ValueError("Дублирование или нарушение порядка сессий владения")
    if initial not in sessions or not sessions or sessions[-1] != end or end <= initial:
        raise ValueError("Границы календаря владения отсутствуют")
    if initial[:4] == end[:4] or initial[5:7] != "12" or end[5:7] != "12":
        raise ValueError("Требуются начальное и конечное закрытия декабря")
    start = sessions.index(initial)
    held = sessions[start + 1:]
    positions = {day: index for index, day in enumerate(sessions)}
    years = []
    transitions = []
    covered = []
    previous_end = initial
    for year, group in groupby(held, key=lambda day: day[:4]):
        days = list(group)
        if int(year) != int(previous_end[:4]) + 1 or days[0][5:7] != "01" or days[-1][5:7] != "12":
            raise ValueError(f"Год {year} представлен не целиком")
        delta = positions[days[0]] - positions[previous_end]
        if delta != 1:
            raise ValueError(f"Непоследовательные сессии на переходе к {year}")
        years.append({
            "year": year,
            "opening_close": previous_end,
            "first_session": days[0],
            "last_session": days[-1],
            "sessions": len(days),
        })
        if len(years) > 1:
            transitions.append({
                "from_year": previous_end[:4], "to_year": year, "last_session": previous_end,
                "next_session": days[0], "session_step": delta, "missed": delta - 1, "duplicated": 0,
            })
        covered.extend(days)
        previous_end = days[-1]
    if covered != held or len(set(covered)) != len(held):
        raise ValueError("Календарь владения содержит разрыв или повтор")
    return years, transitions


def cut_effect(schedules, cut):
    rows = []
    for schedule in schedules:
        pairs = schedule["pairs"]
        rows.append({
            "asof": schedule["asof"],
            "pairs_retained": sum(pair["start"] >= cut and pair["end"] >= cut for pair in pairs),
            "pairs_with_253_retained": sum(pair["first_session"] >= cut for pair in pairs),
            "signal_calendar_retained": schedule["asof"] >= cut,
            "signal_253_retained": schedule["signal_first_session"] >= cut,
        })
    return rows


def primary_study(root, days, sessions, schedules):
    first = schedules[0]["pairs"][0]["start"]
    at = {schedule["asof"]: schedule for schedule in schedules}
    known = {}
    windows = []
    initial, last = None, None
    for day, state in snapshots(feed.LAST, root, PRIMARY, days, sessions, first):
        known[day] = state
        if day not in at:
            continue
        schedule = at[day]
        result = decision_view(schedule, known)
        if day == feed.FIRST:
            initial = result
        if day == feed.LAST:
            last = result
        pairs = result["pairs"]
        starts = [pair["start_state"] for pair in pairs]
        windows.append({
            "asof": day,
            "first_start": pairs[0]["start"], "first_start_253": pairs[0]["first_session"],
            "last_start": pairs[-1]["start"], "last_end": pairs[-1]["end"],
            "signal_first_session": schedule["signal_first_session"], "pairs": len(pairs),
            "aapl_present_starts": sum(start["membership"] == "PRESENT" for start in starts),
            "aapl_both_observed": sum(
                pair["start_state"]["observed"] is True and pair["end_observed"] is True for pair in pairs
            ),
            "aapl_complete_field_starts": sum(len(start["available_fields"]) == len(FIELDS) for start in starts),
            "aapl_early253_starts": sum(start["early"]["status"] == "OK" for start in starts),
            "aapl_funds253_starts": sum(start["funds"]["status"] == "OK" for start in starts),
            "aapl_index_exits": sum(pair["transition"] == "EXITED" for pair in pairs),
            "aapl_signal_observed": state["observed"],
            "aapl_signal_available_fields": len(state["available_fields"]),
            "aapl_signal_early253": state["early"]["status"],
            "aapl_signal_funds253": state["funds"]["status"],
        })
    if initial is None or last is None or len(windows) != len(schedules):
        raise ValueError("Не все сигналы привязаны к фактическим срезам")
    return windows, initial, last


def calculate(root):
    days, sessions = feed.dates(feed.LAST), feed.sessions(feed.LAST)
    session_positions = {day: index for index, day in enumerate(sessions)}
    first = days.index(feed.FIRST)
    schedules = [
        window(day, days[:index + 1], sessions[:session_positions[day] + 1])
        for index, day in enumerate(days[first:], start=first)
    ]
    unique = {}
    for schedule in schedules:
        for pair in schedule["pairs"]:
            if unique.setdefault(pair["start"], pair) != pair:
                raise ValueError(f"Разные границы для старта {pair['start']}")
    if len(schedules) != 300 or len(unique) != 359:
        raise ValueError("Календарь должен содержать 300 сигналов и 359 различных пар")

    holding_sessions = feed.sessions(feed.END)
    years, boundaries = holding_calendar(holding_sessions, feed.FIRST, feed.END)
    if len(years) != 25 or len(boundaries) != 24:
        raise ValueError("Не хватает 25 календарных отрезков или 24 переходов")
    windows, initial, last = primary_study(root, days, sessions, schedules)
    if initial != decision(feed.FIRST, root, PRIMARY):
        raise ValueError("Первый запрос изменился при чтении только его префикса")

    mbi = decision(feed.FIRST, root, "MBI")
    cbe = decision("2012-12-31", root, "CBE-201211")
    evaluation = final_state(feed.END, root, PRIMARY)
    return {
        "windows": windows,
        "pair_calendar": list(unique.values()),
        "annual": years,
        "boundaries": boundaries,
        "cut": cut_effect(schedules, CUTOFF),
        "first_aapl": initial,
        "last_aapl": last,
        "first_mbi": mbi,
        "exit_cbe": cbe,
        "evaluation": evaluation,
    }
