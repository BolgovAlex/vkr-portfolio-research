"""Датированная фиксация долей и отдельная диагностика старого пути S04"""

import sys
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r128.results.sol_2.api import carry
from r129 import feed

from api import CAPITAL, FIELDS, core_weights, lots_from_snapshot, snapshot, unique_cusips


LOT_REASONS = ("NO_CUSIP", "AMBIGUOUS_CUSIP", "NO_ENTRY", "QUOTE_UNKNOWN", "INVALID_PRICE")


def decimal_text(value, digits=9):
    number = Decimal(value.numerator) / Decimal(value.denominator)
    return format(number, f".{digits}f")


def freeze(signal):
    view = snapshot(signal)
    weights, cash = core_weights(view)
    return {"view": view, "weights": weights, "cash": cash}


def signal_totals(decision):
    view, weights = decision["view"], decision["weights"]
    members = view["members"]
    core = sum(row["core"] for row in members.values())
    full = sum(row["full"] for row in members.values())
    return {
        "day": view["day"],
        "members": len(members), "core": core, "full": full,
        "with_permno": sum(row["permno"] is not None for row in members.values()),
        "with_cusip": sum(row["cusip"] is not None for row in members.values()),
        "core_with_cusip": sum(row["core"] and row["cusip"] is not None for row in members.values()),
        "core_with_permno": sum(row["core"] and row["permno"] is not None for row in members.values()),
        "status": "OK" if core else "EMPTY",
        "target_weight": sum(weights.values(), Fraction(0)),
        "cash_weight": decision["cash"],
    }


def calendar_index(through):
    days = feed.sessions(through)
    return days, {day: index for index, day in enumerate(days)}


def checked_span(frame, start, end, calendar):
    sessions, index = calendar
    if frame["start"] != start or frame["day"] != end or start not in index or end not in index:
        raise ValueError(f"Границы кадра не соответствуют закрытиям {start} / {end}")
    expected = sessions[index[start]:index[end] + 1]
    if len(expected) < 2 or frame["span"] != expected:
        raise ValueError(f"Сессии кадра расходятся с календарем {end}")
    return expected[1:]


def _edge_rows(frame, following, days):
    start, end = frame["start"], frame["day"]
    edge = days[-1]
    expected = set(days)
    older, newer = {}, {}
    actions = []
    for row in frame["nominal"]:
        if row["anchor"] != start:
            continue
        if row["date"] not in expected or not start < row["date"] <= end:
            raise ValueError(f"Сессия выходит за старый путь {start}")
        older.setdefault(row["security_id"], []).append(row)
    for row in frame["actions"]:
        if not start < row["day"] <= end:
            raise ValueError(f"Событие за границей старого месяца {end}")
        actions.append(row)
    if following is not None:
        for row in following["nominal"]:
            if row["date"] != edge:
                continue
            if row["anchor"] == start:
                older.setdefault(row["security_id"], []).append(row)
            elif row["anchor"] == end:
                newer.setdefault(row["security_id"], []).append(row)
        for row in following["actions"]:
            if end < row["day"] <= edge:
                actions.append(row)
    return older, newer, actions


def holder(start, end, key, days, expected, old_rows, new_rows, actions):
    """Сохранить старую отметку и разделить пределы оценки и количества"""
    evidence = carry(start, end, key, days[-1], old_rows + new_rows, actions)
    path_days = {row["date"] for row in old_rows if row["kind"] == "path"}
    complete = path_days == expected
    quantity_ok = evidence["quantity_ok"] if complete else None
    value_ok = evidence["value_ok"] if complete else None
    full = complete and evidence["old_full_price_path"]
    if not complete:
        reason = "OLD_CALENDAR_GAP"
    elif quantity_ok is True and value_ok is True and not full:
        reason = "OLD_DAILY_PRICE_GAP"
    else:
        reason = evidence["reason"]
    return {
        "old_edge_price": evidence["old_price"],
        "old_units": evidence["old_holder_multiplier"] if complete else None,
        "complete_dates": complete,
        "old_path_priced": full,
        "quantity_ok": quantity_ok,
        "value_ok": value_ok,
        "reason": reason,
        "state": "KEEP_OLD_IF_HELD",
        "delivery": "UNKNOWN",
    }


def account_view(decision, frame, following, calendar):
    """Выгрузить архивные статусы только после фиксации долей"""
    view, weights = decision["view"], decision["weights"]
    start = view["day"]
    position = feed.CALENDAR.index(start)
    end = feed.CALENDAR[position + 1]
    days = checked_span(frame, start, end, calendar)
    censored = end == feed.END
    if censored != (following is None):
        raise ValueError(f"Неправильный правый край пути {end}")
    if following is not None:
        next_end = feed.CALENDAR[position + 2]
        days.append(checked_span(following, end, next_end, calendar)[0])
    old, new, actions = _edge_rows(frame, following, days)
    limits = lots_from_snapshot(view, weights, frame)
    cusips = unique_cusips(view)
    expected = set(days)
    paths = {}
    for ticker, budget_weight in weights.items():
        key = view["members"][ticker]["cusip"]
        if budget_weight and key is not None and cusips[key] == 1 and key in old:
            paths[ticker] = holder(start, end, key, days, expected, old[key], new.get(key, []), actions)
    return {
        "end": end, "entry_session": days[0], "edge": days[-1], "expected_old_sessions": len(days),
        "right_censored": censored,
        "s04_on_signal": any(
            row["anchor"] == start and row["kind"] == "entry" and row["date"] == days[0] for row in frame["nominal"]
        ),
        "limits": limits, "holders": paths,
    }


def account_totals(decision, result):
    row = signal_totals(decision)
    weights, limits, holders = decision["weights"], result["limits"], result["holders"]
    priced = [ticker for ticker, w in weights.items() if w and limits[ticker]["price"] is not None]
    no_price = {
        reason: sum((weights[ticker] for ticker in weights if limits[ticker]["reason"] == reason), Fraction(0))
        for reason in LOT_REASONS
    }
    priced_weight = sum((weights[ticker] for ticker in priced), Fraction(0))
    missing_weight = sum(no_price.values(), Fraction(0))
    residual = sum((limits[ticker]["residual"] for ticker in priced), Fraction(0))
    rounded = sum((limits[ticker]["price"] * limits[ticker]["quantity"] for ticker in priced), Fraction(0))
    if priced_weight + missing_weight != row["target_weight"] or rounded + residual != CAPITAL * priced_weight:
        raise ValueError(f"Доли и остаток не сходятся на {row['day']}")
    return {
        **row,
        **{key: result[key] for key in ("end", "entry_session", "edge", "expected_old_sessions", "right_censored", "s04_on_signal")},
        "priced": len(priced),
        "missing_price": row["core"] - len(priced),
        "zero_by_rounding": sum(limits[ticker]["quantity"] == 0 for ticker in priced),
        "priced_weight": priced_weight,
        "missing_price_weight": missing_weight,
        "rounding_weight": residual / CAPITAL,
        "whole_quantity_weight": rounded / CAPITAL,
        "rounding_usd": residual,
        **{reason.lower() + "_weight": weight for reason, weight in no_price.items()},
        "old_path_keys": len(holders),
        "calendar_gap_keys": sum(not h["complete_dates"] for h in holders.values()),
        "full_old_price_weight": sum((weights[t] for t, h in holders.items() if h["old_path_priced"]), Fraction(0)),
        "old_edge_price_weight": sum((weights[t] for t, h in holders.items() if h["old_edge_price"] is not None), Fraction(0)),
        "old_units_weight": sum((weights[t] for t, h in holders.items() if h["old_units"] is not None), Fraction(0)),
        "old_valued_weight": sum(
            (weights[t] for t, h in holders.items() if h["old_path_priced"] and h["old_units"] is not None), Fraction(0),
        ),
        "transfer_quantity_weight": sum((weights[t] for t, h in holders.items() if h["quantity_ok"] is True), Fraction(0)),
        "transfer_value_weight": sum((weights[t] for t, h in holders.items() if h["old_path_priced"] and h["value_ok"] is True), Fraction(0)),
        "conflicting_value_weight": sum((weights[t] for t, h in holders.items() if h["value_ok"] is False), Fraction(0)),
        "priced_path_positive_lots": sum(
            h["old_path_priced"] and h["old_units"] is not None and (limits[t]["quantity"] or 0) > 0
            for t, h in holders.items()
        ),
    }


def calculate(root):
    if FIELDS != feed.FIELDS:
        raise ValueError("Перечень полей роли расходится со сверенной описью")
    # Все доли фиксируются до открытия первого кадра учета
    decisions = [freeze(signal) for signal in feed.signals(root)]
    if tuple(item["view"]["day"] for item in decisions) != feed.DAYS or len(decisions) != 300:
        raise ValueError("Нужны все 300 сигналов на исходном календаре")

    reader = iter(feed.accounts(root))
    frame = next(reader, None)
    calendar = calendar_index(feed.END)
    rows = []
    reasons = Counter()
    for decision in decisions:
        if frame is None:
            raise ValueError("Не хватает кадров учета до 31.12.2021")
        following = next(reader, None)
        current = account_view(decision, frame, following, calendar)
        rows.append(account_totals(decision, current))
        reasons.update(row["reason"] for row in current["holders"].values())
        frame = following
    if frame is not None:
        raise ValueError("Лишний кадр после 31.12.2021")
    return rows, reasons
