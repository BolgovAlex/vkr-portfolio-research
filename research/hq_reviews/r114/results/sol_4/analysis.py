"""Сроки наблюдаемости и очереди проверки по агрегатам gaps."""

from collections import Counter, defaultdict
from datetime import date
from fractions import Fraction
from itertools import product

from api import HORIZONS, _count, revisit

FIRST_MONTH = "1997-01"
LAST_MONTH = "2021-12"
WINDOWS = ("1997-01..2021-11", LAST_MONTH, "1997-01..2021-12")
SCOPES = ("all", "p60", "q60")
PRICE_TYPES = ("all", "absent", "blank", "quote", "zero")
STATES = ("RETURNED", "NOT_SEEN", "CENSORED")
ROUTES = ("TRADES", "ISSUE_REVIEW", "UNKNOWN")
GROWTH_WINDOWS = ((1, 5), (5, 21))


def _flag(value, field):
    if value == "":
        return None
    if value in ("0", "1"):
        return int(value)
    raise ValueError(f"STOP неизвестный флаг истории {field}")


def _iso_date(raw, field):
    try:
        value = date.fromisoformat(raw)
    except (ValueError, TypeError) as error:
        raise ValueError(f"STOP недопустимая дата {field}") from error
    if value.isoformat() != raw:
        raise ValueError(f"STOP неверный формат даты {field}")
    return value


def _group(row, month):
    price, membership, last_ret = (row.get(name) for name in ("price", "membership", "last_ret"))
    if price not in PRICE_TYPES[1:] or membership not in ("in", "out", "unknown", "absent"):
        raise ValueError(f"STOP неизвестный тип пропуска или кодов за {month}")
    if last_ret not in ("numeric", "blank", "letter", "special", "absent"):
        raise ValueError(f"STOP неизвестный тип RET за {month}")
    absent = price == "absent"
    if absent != (membership == "absent") or absent != (last_ret == "absent"):
        raise ValueError(f"STOP несогласованное отсутствие строки за {month}")

    signal = _iso_date(row.get("signal"), "signal")
    end = _iso_date(row.get("end"), "end")
    previous_month = date(month.year - (month.month == 1), 12 if month.month == 1 else month.month - 1, 1)
    if signal.replace(day=1) != previous_month or end.replace(day=1) != month:
        raise ValueError(f"STOP границы сигнала и конца расходятся с месяцем {month}")
    n, sessions, positive_days, p_lag, q_lag = (
        _count(row.get(name), name) for name in ("n", "sessions", "positive_days", "p_lag", "q_lag")
    )
    if not n or not 0 <= positive_days < sessions or not 0 <= q_lag <= p_lag <= sessions or p_lag == 0:
        raise ValueError(f"STOP недопустимые числа сессий или пар за {month}")
    p60, q60 = (_flag(row.get(name), name) for name in ("p60", "q60"))
    if p60 is not None and q60 is not None and p60 > q60:
        raise ValueError(f"STOP строгая история выходит за расширенную за {month}")

    statuses = {horizon: revisit(row, horizon) for horizon in HORIZONS}
    return {
        "month": row["month"], "calendar": (row["signal"], row["end"], sessions, row["follow"]), "n": n,
        "price": price, "membership": membership, "p60": p60, "q60": q60,
        "positive_inside": positive_days > 0, "q_complete": q_lag == 0, "end_numeric_ret": last_ret == "numeric",
        "statuses": statuses,
    }


def route(membership, status21):
    """Первое направление проверки пропуска на закрытии."""
    if membership not in ("in", "out", "unknown", "absent") or status21 not in STATES:
        raise ValueError("STOP неизвестное основание маршрута")
    if membership == "in":
        return "TRADES", "ELIGIBLE_ROW"
    if membership == "out":
        return "ISSUE_REVIEW", "OUTSIDE_CODES"
    if membership == "unknown":
        return "ISSUE_REVIEW", "MISSING_CODES"
    if status21 == "RETURNED":
        return "TRADES", "OBSERVED_RETURN_AFTER_ABSENCE"
    if status21 == "NOT_SEEN":
        return "ISSUE_REVIEW", "NO_POSITIVE_IN_21"
    return "UNKNOWN", "FOLLOWUP_CENSORED"


def _ratio(n, d):
    return Fraction(n, d) if d else None


def _outcomes(counter, horizon):
    returned = counter[horizon, "RETURNED"]
    not_seen = counter[horizon, "NOT_SEEN"]
    censored = counter[horizon, "CENSORED"]
    if returned + not_seen + censored != counter["pairs"]:
        raise ValueError("STOP не сошлись численности сроков")
    return returned, not_seen, censored


def _followup_row(counter, horizon):
    returned, not_seen, censored = _outcomes(counter, horizon)
    pairs = counter["pairs"]
    known = returned + not_seen
    full = counter[horizon, "full_follow"]
    full_returned = counter[horizon, "full_follow_returned"]
    return {
        "horizon_sessions": horizon, "pairs": pairs, "returned": returned, "not_seen": not_seen,
        "censored": censored, "known_verdicts": known, "full_follow_pairs": full,
        "returned_with_full_follow": full_returned,
        "returned_rate_known_verdicts": _ratio(returned, known),
        "returned_rate_full_follow": _ratio(full_returned, full),
        "lower_returned_count": returned, "upper_returned_count": returned + censored,
        "lower_rate": _ratio(returned, pairs), "upper_rate": _ratio(returned + censored, pairs),
        "status": "UNDEFINED" if not pairs else "CENSORED" if censored else "KNOWN",
        "reason": "EMPTY_GROUP" if not pairs else "INCOMPLETE_FOLLOWUP" if censored else "",
    }


def _growth_row(counter, earlier, later):
    first_count, _, _ = _outcomes(counter, earlier)
    last_count, _, censored = _outcomes(counter, later)
    n = counter["pairs"]
    added = last_count - first_count
    if not 0 <= added <= n:
        raise ValueError("STOP число возвратов уменьшилось с горизонтом")
    return {
        "from_sessions": earlier, "to_sessions": later, "pairs": n,
        "confirmed_added": added, "possible_added": added + censored,
        "lower_gain": _ratio(added, n), "upper_gain": _ratio(added + censored, n),
        "status": "UNDEFINED" if not n else "CENSORED" if censored else "KNOWN",
        "reason": "EMPTY_GROUP" if not n else "INCOMPLETE_FOLLOWUP" if censored else "",
    }


def _context(counter):
    return {name: counter[name] for name in ("pairs", "no_positive_in_month", "positive_in_month",
                                              "numeric_ret_at_end", "complete_quoted_month",
                                              "zero_inside_returned_21", "zero_inside_not_seen_21",
                                              "zero_inside_censored_21")}


def analyze(rows):
    by_group, by_route, by_month, unknown_flags = (defaultdict(Counter) for _ in range(4))
    calendar = {}
    for raw in rows:
        month_value = raw.get("month")
        if not isinstance(month_value, str):
            raise ValueError("STOP отсутствует календарный месяц")
        month = _iso_date(f"{month_value}-01", "month")
        if not FIRST_MONTH <= month_value <= LAST_MONTH:
            continue
        row = _group(raw, month)
        if calendar.setdefault(month_value, row["calendar"]) != row["calendar"]:
            raise ValueError(f"STOP разный календарь у строк за {month_value}")

        n = row["n"]
        status21 = row["statuses"][21]
        channel, reason = route(row["membership"], status21)
        windows = (WINDOWS[1] if month_value == LAST_MONTH else WINDOWS[0], WINDOWS[2])
        scopes = ("all", *(scope for scope in SCOPES[1:] if row[scope] == 1))
        context = {
            "pairs": n, "positive_in_month": n if row["positive_inside"] else 0,
            "no_positive_in_month": 0 if row["positive_inside"] else n,
            "numeric_ret_at_end": n if row["end_numeric_ret"] else 0,
            "complete_quoted_month": n if row["q_complete"] else 0,
        }
        if not row["positive_inside"]:
            context[f"zero_inside_{status21.lower()}_21"] = n
        for win in windows:
            for scope in SCOPES[1:]:
                if row[scope] is None:
                    unknown_flags[win][scope] += n
        follow = int(row["calendar"][-1])
        for win, scope in product(windows, scopes):
            for price in ("all", row["price"]):
                cell = by_group[win, scope, price]
                cell.update(context)
                for horizon, state in row["statuses"].items():
                    cell[horizon, state] += n
                    if follow >= horizon:
                        cell[horizon, "full_follow"] += n
                        if state == "RETURNED":
                            cell[horizon, "full_follow_returned"] += n
            target = by_route[win, scope, channel, reason, row["price"], row["membership"]]
            target.update(context)
            target[21, status21] += n
        for scope in scopes:
            monthly = by_month[month_value, scope]
            monthly.update(context)
            monthly[21, status21] += n

    returns, increments, context_rows = [], [], []
    for win, scope, price in product(WINDOWS, SCOPES, PRICE_TYPES):
        counter = by_group[win, scope, price]
        labels = {"window": win, "cohort": scope, "price": price}
        returns.extend({**labels, **_followup_row(counter, h)} for h in HORIZONS)
        increments.extend({**labels, **_growth_row(counter, earlier, later)} for earlier, later in GROWTH_WINDOWS)
        context_rows.append({**labels, **_context(counter)})

    routes = [
        {"window": win, "cohort": scope, "route": channel, "reason": reason, "price": price, "membership": membership,
         **_context(counter), **{f"{state.lower()}_21": counter[21, state] for state in STATES}}
        for (win, scope, channel, reason, price, membership), counter in sorted(by_route.items())
    ]
    monthly = [
        {"month": month, "cohort": scope, "signal": calendar[month][0], "end": calendar[month][1],
         "sessions": calendar[month][2], "follow": int(calendar[month][3]), **_context(counter),
         **{f"{state.lower()}_21": counter[21, state] for state in STATES}}
        for (month, scope), counter in sorted(by_month.items())
    ]
    route_totals = [
        {"window": win, "cohort": scope, **{ch: sum(r["pairs"] for r in routes if
                                                  (r["window"], r["cohort"], r["route"]) == (win, scope, ch))
                                          for ch in ROUTES}}
        for win, scope in product(WINDOWS, SCOPES)
    ]
    return {
        "returns": returns, "increments": increments, "month_context": context_rows,
        "routes": routes, "monthly": monthly, "route_totals": route_totals,
        "history_flag_unknown": [{"window": win, **{scope: unknown_flags[win][scope] for scope in SCOPES[1:]}}
                                 for win in WINDOWS],
        "months_with_gaps": len(calendar),
    }
