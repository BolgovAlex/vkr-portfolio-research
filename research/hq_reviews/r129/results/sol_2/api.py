"""Состав на сигнале и арифметический предел количества R129"""

import csv
from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction
from functools import cache
from pathlib import Path


FIELDS = (
    "momentum_21", "momentum_63", "momentum_126", "momentum_252",
    "volatility_21_annualized", "volatility_63_annualized", "drawdown_252", "rsi_14",
    "relative_volume_20", "parkinson_21_annualized", "atr_14_pct",
)
CAPITAL = 100_000
QUOTE = "conditional_nominal_vendor_close"


def _day(value) -> str:
    if isinstance(value, str):
        try:
            if date.fromisoformat(value).isoformat() == value and value <= "2021-12-31":
                return value
        except ValueError:
            pass
    raise ValueError("Нужна точная дата ISO в пределах 2021 года")


def _number(value):
    if type(value) not in (int, float, str, Decimal, Fraction):
        return None
    try:
        value = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return value if value > 0 else None


def snapshot(signal):
    """Вернуть все метки с пригодностью полей и отдельными ключами выпуска"""
    if not isinstance(signal, dict) or not isinstance(signal.get("members"), dict):
        raise ValueError("Нет словаря состава на сигнале")
    day = _day(signal.get("day"))
    selected = {}
    for ticker, member in signal["members"].items():
        if not isinstance(ticker, str) or not ticker or not isinstance(member, dict):
            raise ValueError(f"Неверный ключ состава {day}")
        values = member.get("values")
        if not isinstance(values, dict) or values.keys() != set(FIELDS) or not {"cusip", "permno"} <= member.keys():
            raise ValueError(f"Структура входных полей не совпадает с описью {day}")
        cusip, permno = member["cusip"], member["permno"]
        if any(key is not None and (not isinstance(key, str) or not key) for key in (cusip, permno)):
            raise ValueError(f"Неправильный тип кандидата ключа {day}")
        has_key = cusip is not None or permno is not None
        missing = [field for field in FIELDS if values[field] is None]
        missing_core = [field for field in FIELDS[:8] if values[field] is None]
        if not has_key:
            reason = "NO_DATED_KEY_AND_CORE_FIELDS" if missing_core else "NO_DATED_KEY"
        elif missing_core:
            reason = "MISSING_CORE_FIELDS"
        else:
            reason = "MISSING_FULL_FIELDS" if missing else "OK"
        selected[ticker] = {
            "core": has_key and not missing_core,
            "full": has_key and not missing,
            "cusip": cusip,
            "permno": permno,
            "reason": reason,
            "observed": member.get("observed"),
            "missing_fields": missing,
            "identity_reason": member.get("reason"),
        }
    return {"day": day, "members": selected}


def core_weights(view):
    """Контрольная формула CORE с исходным знаменателем на сигнале"""
    members = view["members"]
    count = sum(member["core"] for member in members.values())
    positive = min(Fraction(1, 10), Fraction(4, 5 * count)) if count else Fraction(0)
    weights = {ticker: positive if member["core"] else Fraction(0) for ticker, member in members.items()}
    return weights, 1 - count * positive


def unique_cusips(view):
    return Counter(member["cusip"] for member in view["members"].values() if member["cusip"] is not None)


@cache
def _entry_dates():
    reviews = Path(__file__).resolve().parents[3]
    with (reviews / "r124/shared/dates.csv").open(encoding="utf-8", newline="") as stream:
        months = [row["day"] for row in csv.DictReader(stream)]
    with (reviews / "r126/shared/sessions.csv").open(encoding="utf-8", newline="") as stream:
        sessions = [row["day"] for row in csv.DictReader(stream)]
    next_session = dict(zip(sessions, sessions[1:]))
    return {start: (end, next_session[start]) for start, end in zip(months, months[1:])}


def _entry_session(day, frame):
    if not isinstance(frame, dict) or frame.get("start") != day or not isinstance(frame.get("nominal"), list):
        raise ValueError("Нужен первый кадр учета с началом на сигнале")
    end = _day(frame.get("day"))
    span = frame.get("span")
    if (
        not isinstance(span, (list, tuple)) or len(span) < 2 or span[0] != day or span[-1] != end
        or list(span) != sorted(set(_day(current) for current in span))
    ):
        raise ValueError(f"Неверный календарь первого кадра {day}")
    dates = _entry_dates().get(day)
    if dates is None:
        raise ValueError(f"Сигнал вне календаря месячных закрытий {day}")
    expected_end, first = dates
    if end != expected_end:
        raise ValueError(f"Ожидалось следующее месячное закрытие {expected_end}")
    if span[1] != first:
        raise ValueError(f"Ожидалась первая сессия XNYS {first}")
    return first


def lots_from_snapshot(view, weights, frame):
    members, day = view["members"], view["day"]
    if not isinstance(weights, dict) or weights.keys() != members.keys():
        raise ValueError(f"Веса должны быть по всем меткам исходного состава {day}")
    if any(type(w) not in (Fraction, int) or w < 0 for w in weights.values()) or sum(weights.values()) > 1:
        raise ValueError(f"Неверная доля капитала {day}")
    first = _entry_session(day, frame)
    entries = {}
    for row in frame["nominal"]:
        if row.get("kind") != "entry" or row.get("anchor") != day or row.get("date") != first:
            continue
        key = row.get("security_id")
        if not isinstance(key, str) or not key or not {"price", "quote"} <= row.keys():
            raise ValueError(f"Неполный ключ или цена назначения {first}")
        if key in entries:
            raise ValueError(f"Повтор назначения {first}")
        entries[key] = row

    cusips = unique_cusips(view)
    result = {}
    for ticker, weight in weights.items():
        key = members[ticker]["cusip"]
        price, quantity, residual = None, None, None
        if not weight:
            quantity, residual, reason = 0, Fraction(0), "ZERO_WEIGHT"
        elif key is None:
            reason = "NO_CUSIP"
        elif cusips[key] != 1:
            reason = "AMBIGUOUS_CUSIP"
        elif key not in entries:
            reason = "NO_ENTRY"
        elif entries[key]["quote"] != QUOTE:
            reason = "QUOTE_UNKNOWN"
        else:
            price = _number(entries[key]["price"])
            if price is None:
                reason = "INVALID_PRICE"
            else:
                budget = CAPITAL * weight
                quantity = budget // price
                residual = budget - quantity * price
                reason = "OK" if quantity else "BELOW_ONE_SHARE"
        result[ticker] = {"price": price, "quantity": quantity, "residual": residual, "reason": reason}
    return result


def lots(signal, weights, frame):
    """Вернуть цену назначения, целый предел и неиспользованный бюджет метки"""
    return lots_from_snapshot(snapshot(signal), weights, frame)
