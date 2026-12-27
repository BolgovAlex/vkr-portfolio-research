from bisect import bisect_left, bisect_right
from datetime import date

from adapter import MODELS, PASSES, START, need


SCOPE = "R58_STATIC_CALENDAR"
UNKNOWN = "UNKNOWN"


def index_settlements(session_days, rows):
    indexed = {}
    for row in rows:
        sale = row["sale_date"]
        need(sale not in indexed, sale, "Дубль даты расчета")
        t2 = row["settlement_t_plus_2"]
        on_or_after = row["first_open_on_or_after"]
        after = row["first_open_strictly_after"]
        if t2 != UNKNOWN:
            need(date.fromisoformat(t2).isoformat() == t2 and t2 > sale, sale, "T+2 раньше продажи")
            lo, hi = bisect_left(session_days, t2), bisect_right(session_days, t2)
            need(on_or_after == (session_days[lo] if lo < len(session_days) else UNKNOWN)
                 and after == (session_days[hi] if hi < len(session_days) else UNKNOWN),
                 sale, "Расчет не совпал с первым допустимым открытием")
        else:
            need(on_or_after == after == UNKNOWN, sale, "Нет подтвержденной даты T+2")
        indexed[sale] = row
    need(indexed.keys() == set(session_days), "settlements", "Неполное покрытие дат расчета", "UNKNOWN")
    return indexed


def date_difference(start, end):
    return (date.fromisoformat(end) - date.fromisoformat(start)).days


def liquidity_table(grid, session_days, settlements):
    signals = list(grid)
    day_index = {day: i for i, day in enumerate(session_days)}
    rows = []
    for i, signal in enumerate(signals):
        window_days, _ = grid[signal]
        execution, cutoff = window_days[0], window_days[-1]
        entry = settlements[execution]
        release = entry["first_open_strictly_after"]
        on_or_after = entry["first_open_on_or_after"]
        t2 = entry["settlement_t_plus_2"]
        planned_trade_index = day_index[execution]
        t2_market = session_days[planned_trade_index + 2]
        known = release != UNKNOWN
        waiting = day_index[release] - planned_trade_index - 1 if known else UNKNOWN
        before_cutoff = [d for d in window_days
                         if settlements[d]["first_open_strictly_after"] != UNKNOWN
                         and settlements[d]["first_open_strictly_after"] <= cutoff]
        after_cutoff = [d for d in window_days
                        if settlements[d]["first_open_strictly_after"] != UNKNOWN
                        and settlements[d]["first_open_strictly_after"] > cutoff]
        unknown = [d for d in window_days if settlements[d]["first_open_strictly_after"] == UNKNOWN]
        next_signal = signals[i + 1] if i + 1 < len(signals) else ""
        need(not next_signal or next_signal == cutoff, signal, "Граница следующего сигнала расходится с окном")
        rows.append({
            "signal": signal, "potential_sale_close": execution, "settlement_t_plus_2": t2,
            "second_trading_session_after_sale": t2_market,
            "settlement_matches_trade_t2": ("YES" if t2 == t2_market else "NO") if t2 != UNKNOWN else UNKNOWN,
            "open_on_or_after": on_or_after, "open_strictly_after": release,
            "sessions_unavailable_after_sale": waiting,
            "sessions_including_sale_day": waiting + 1 if known else UNKNOWN,
            "dollar_calendar_days_strict": date_difference(execution, release) if known else UNKNOWN,
            "dollar_calendar_days_on_or_after": date_difference(execution, on_or_after)
            if on_or_after != UNKNOWN else UNKNOWN,
            "calendar_days_extra_strict": date_difference(on_or_after, release)
            if on_or_after != UNKNOWN and known else UNKNOWN,
            "cutoff": cutoff, "cutoff_type": "NEXT_SIGNAL" if next_signal else "HORIZON_END",
            "next_signal": next_signal, "next_execution": grid[next_signal][0][0] if next_signal else "",
            "available_by_cutoff": ("YES" if release <= cutoff else "NO") if known else UNKNOWN,
            "sessions_from_release_to_cutoff": day_index[cutoff] - day_index[release] if known else UNKNOWN,
            "latest_sale_released_by_cutoff": before_cutoff[-1] if before_cutoff else "",
            "first_later_sale_released_after_cutoff": after_cutoff[0] if after_cutoff else "",
            "first_sale_with_unknown_release": unknown[0] if unknown else "",
            "actual_cash_available": UNKNOWN, "scope": SCOPE,
        })
    return rows


def total_or_unknown(rows, key):
    return sum(row[key] for row in rows) if all(type(row[key]) is int for row in rows) else UNKNOWN


def liquidity_summary(rows):
    by_next_signal = [r for r in rows if r["cutoff_type"] == "NEXT_SIGNAL"]
    margins = [r["sessions_from_release_to_cutoff"] for r in by_next_signal]
    return {
        "scope": SCOPE, "potential_sales": len(rows),
        "one_conditional_usd_per_potential_sale": 1,
        "dollar_calendar_days_strict": total_or_unknown(rows, "dollar_calendar_days_strict"),
        "dollar_calendar_days_on_or_after": total_or_unknown(rows, "dollar_calendar_days_on_or_after"),
        "calendar_days_extra_strict": total_or_unknown(rows, "calendar_days_extra_strict"),
        "dollar_sessions_after_sale": total_or_unknown(rows, "sessions_unavailable_after_sale"),
        "dollar_sessions_including_sale_day": total_or_unknown(rows, "sessions_including_sale_day"),
        "settlement_matches_trade_t2": sum(r["settlement_matches_trade_t2"] == "YES" for r in rows),
        "release_before_or_at_next_signal": sum(r["available_by_cutoff"] == "YES" for r in by_next_signal),
        "next_signals_in_scope": len(by_next_signal),
        "least_sessions_from_release_to_next_signal": min(margins) if all(type(v) is int for v in margins) else UNKNOWN,
        "actual_cash_available": UNKNOWN,
    }


def plan_table(grid, session_days, slot_rows, liquidity):
    slots = {}
    for slot in slot_rows:
        key = slot["path"], slot["model"], slot["signal"]
        need(key not in slots and slot["authorization"] == "NOT_GRANTED",
             "/".join(key), "Дубль слота или неизвестный допуск")
        slots[key] = slot
    expected = {(mode, model, signal) for mode in PASSES for model in MODELS for signal in grid}
    need(slots.keys() == expected and len({r["slot"] for r in slots.values()}) == 72,
         "slots", "Нужны 72 уникальных закрытых слота")
    previous = dict(zip(session_days, [START, *session_days[:-1]], strict=True))
    following = dict(zip(session_days, [*session_days[1:], ""], strict=True))
    first_sessions = {days[0] for days, _ in grid.values()}
    after_close_signal = {previous[d] for d in first_sessions}
    releases = {row["open_strictly_after"]: row["potential_sale_close"] for row in liquidity
                if row["open_strictly_after"] != UNKNOWN}
    result = []
    for mode in PASSES:
        for model in MODELS:
            for signal, (window_days, _) in grid.items():
                slot = slots[mode, model, signal]
                need(slot["execution"] == window_days[0] and slot["end"] == window_days[-1]
                     and int(slot["sessions"]) == len(window_days), slot["slot"], "Календарь слота расходится с окном")
                for day in window_days:
                    closing_phase = ("SIGNAL_AFTER_CLOSE" if day in after_close_signal
                                     else "YEAR_END_CLOSE" if not following[day] else "CARRY_OWN_CLOSE")
                    result.append({
                        "pass": mode, "model": model, "slot": int(slot["slot"]), "window_signal": signal,
                        "previous_close": previous[day], "valuation_close": day,
                        "in_account_key": f"{mode}/{model}/{previous[day]}",
                        "out_account_key": f"{mode}/{model}/{day}",
                        "trade_phase": "FIRST_CLOSE_IF_ADMITTED" if day in first_sessions else "NO_NEW_PACKAGE",
                        "potential_sale_release_on_open_from": releases.get(day, ""),
                        "next_valuation": following[day], "after_close": closing_phase,
                        "phase_sequence": "OPEN_RELEASE|RIGHTS_ON_INCOMING_STOCK|CLOSE_EXECUTION|PLAN_CLOSE|NAV",
                        "slot_authorization": slot["authorization"], "scope": SCOPE,
                    })
    return result
