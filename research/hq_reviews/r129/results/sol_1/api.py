"""Условные равные доли на одном сигнале R129"""

from datetime import date
from fractions import Fraction

FIELDS = (
    "momentum_21",
    "momentum_63",
    "momentum_126",
    "momentum_252",
    "volatility_21_annualized",
    "volatility_63_annualized",
    "drawdown_252",
    "rsi_14",
    "relative_volume_20",
    "parkinson_21_annualized",
    "atr_14_pct",
)
MODES = ("ALL", "CORE", "FULL", "FILL")
STOCK_CAP = Fraction(4, 5)
TICKER_CAP = Fraction(1, 10)
ZERO = Fraction(0)


def key_known(member):
    candidates = (member.get("permno"), member.get("cusip"))
    if any(key is not None and (not isinstance(key, str) or not key.strip()) for key in candidates):
        raise ValueError("Кандидат PERMNO или CUSIP должен быть непустой строкой либо None")
    return any(key is not None for key in candidates)


def missing_fields(member, fields=FIELDS):
    values = member.get("values")
    if not isinstance(values, dict):
        raise ValueError("Строке состава нужен словарь values")
    return tuple(field for field in fields if values.get(field) is None)


def invested_fraction(count):
    return min(STOCK_CAP, TICKER_CAP * count)


def _members(signal):
    if not isinstance(signal, dict) or not isinstance(signal.get("day"), str):
        raise ValueError("Нужен сигнал с датой YYYY-MM-DD")
    day = signal["day"]
    try:
        parsed = date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("Нужна дата сигнала YYYY-MM-DD") from exc
    if parsed.isoformat() != day:
        raise ValueError("Нужна дата сигнала YYYY-MM-DD")
    members = signal.get("members")
    if not isinstance(members, dict):
        raise ValueError("Сигналу нужен словарь members")
    for ticker, member in members.items():
        if not isinstance(ticker, str) or not ticker.strip() or not isinstance(member, dict):
            raise ValueError("members: нужна точная непустая метка и строка состава")
    return members


def _fill_selected(members, fill):
    if not isinstance(fill, dict) or fill.keys() != members.keys():
        raise ValueError("FILL требует результат Astra по всем меткам этого сигнала")
    selected = set()
    for ticker, row in fill.items():
        if not isinstance(row, dict) or type(row.get("ready")) is not bool:
            raise ValueError("FILL: у каждой метки нужен логический ready")
        if row["ready"]:
            selected.add(ticker)
    return selected


def weights(signal, mode, fill=None) -> dict:
    """Вернуть точные доли всех меток и остаток денег"""
    if mode not in MODES:
        raise ValueError("Режим должен быть ALL, CORE, FULL или FILL")
    members = _members(signal)
    if mode == "ALL":
        selected = members
    elif mode == "FILL":
        selected = _fill_selected(members, fill)
    else:
        fields = FIELDS[:8] if mode == "CORE" else FIELDS
        selected = {
            ticker for ticker, member in members.items()
            if key_known(member) and not missing_fields(member, fields)
        }

    invested = invested_fraction(len(selected))
    each = invested / len(selected) if selected else ZERO
    return {
        "day": signal["day"],
        "weights": {ticker: each if ticker in selected else ZERO for ticker in members},
        "cash": Fraction(1) - invested,
        "status": "OK" if selected else "EMPTY",
    }
