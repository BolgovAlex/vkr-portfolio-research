"""Целые цены, граница допустимости и две базы относительного сдвига"""

from fractions import Fraction
from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location
import sys

HQ = Path(__file__).resolve().parents[3]
BASIS = 10_000
CENT_MICRO = 10_000
FEE_BP = 3
CODES = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
DIRECTIONS = {"buy": 1, "sell": -1}


def hq_module(name, relative):
    spec = spec_from_file_location(name, HQ / relative)
    if spec is None or spec.loader is None:
        raise ImportError(f"Модуль недоступен: {relative}")
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def signal_mark(code, session_index):
    """Фиксированная формула PLAN для отметки в этой же сессии"""

    if code not in CODES or type(session_index) is not int or not 0 <= session_index <= 252:
        raise ValueError("Непригодный учебный ключ отметки")
    i = int(code[-7:])
    u = (session_index + 7 * i) % 40
    return 900 + 11 * i + (i % 3 - 1) * (session_index // 8) + min(u, 40 - u)


def band_limit(mark, side):
    """Наиболее широкий целый лимит, остающийся внутри полосы 500 б.п."""

    if type(mark) is not int or mark <= 0:
        raise ValueError("Нужна положительная отметка в целых центах")
    return mark + DIRECTIONS[side] * (mark // 20)


def bp(ticks, price):
    return str(Fraction(ticks * BASIS, price))


def price_fields(mark, close, limit, side):
    direction = DIRECTIONS[side]
    if any(type(p) is not int or p <= 0 for p in (mark, limit)) or (
        close is not None and (type(close) is not int or close <= 0)
    ):
        raise ValueError("Цены должны быть положительными целыми центами")
    failure = limit + direction
    step_from_signal = max(0, direction * (failure - mark)) if failure > 0 else None
    adverse = direction * (close - mark) if close is not None else None
    tick_to_fail = None
    if close is not None and failure > 0:
        tick_to_fail = max(0, direction * (failure - close))
    allowed_ticks = direction * (limit - mark)
    return {
        "signal_mark_cents": mark,
        "adverse_close_cents": adverse,
        "adverse_close_bp_from_signal": bp(adverse, mark) if adverse is not None else None,
        "allowed_bp_from_signal": bp(allowed_ticks, mark),
        "rounding_vs_500_bp": str(Fraction(allowed_ticks * BASIS, mark) - 500),
        "first_reject_limit_price_cents": failure if failure > 0 else None,
        "first_reject_cents_from_signal": step_from_signal,
        "first_reject_bp_from_signal": bp(step_from_signal, mark) if step_from_signal is not None else None,
        "first_reject_vs_500_bp": str(Fraction(step_from_signal * BASIS, mark) - 500)
        if step_from_signal is not None else None,
        "additional_adverse_cents_from_close": tick_to_fail,
        "additional_adverse_bp_from_close": bp(tick_to_fail, close)
        if tick_to_fail is not None and close is not None else None,
        "additional_adverse_bp_from_signal": bp(tick_to_fail, mark) if tick_to_fail is not None else None,
        "additional_shift_status": ("NO_POSITIVE_REFUSAL_PRICE" if failure <= 0 else
                                    "UNKNOWN_CLOSE" if close is None else
                                    "ALREADY_REFUSED" if tick_to_fail == 0 else "DEFINED"),
    }


def nominal_fields(row):
    nominal = abs(row["order_change"]) * row["signal_mark_cents"] * CENT_MICRO
    gross, fee, adverse = row.get("gross_micro"), row.get("fee_micro"), row["adverse_close_cents"]
    return {
        "signal_nominal_micro": nominal,
        "quote_move_micro_at_order_size": abs(row["order_change"]) * adverse * CENT_MICRO
        if adverse is not None else None,
        "fee_bp_of_signal_nominal": str(Fraction(fee * BASIS, nominal)) if fee is not None and nominal else None,
        "fee_bp_of_executed_nominal": str(Fraction(fee * BASIS, gross)) if fee is not None and gross else None,
    }


def weighted(rows):
    result = {}
    for scope in ("any", "buy", "sell"):
        chosen = [r for r in rows if scope == "any" or r["side"] == scope]
        priced = [r for r in chosen if r.get("adverse_close_bp_from_signal") is not None]
        weight = sum(r["signal_nominal_micro"] for r in priced)
        quote_move = sum(r["quote_move_micro_at_order_size"] for r in priced)
        fees = [r["fee_micro"] for r in chosen if r.get("fee_micro") is not None]
        gross = [r["gross_micro"] for r in chosen if r.get("gross_micro") is not None]
        fee_base = [r["signal_nominal_micro"] for r in chosen if r.get("signal_nominal_micro") is not None]
        result[scope] = {
            "orders": len(chosen), "priced_orders": len(priced),
            "status": "NO_ORDERS" if not chosen else "UNKNOWN" if not priced else
            "PARTIAL" if len(chosen) != len(priced) else "DEFINED",
            "priced_signal_nominal_micro": weight,
            "quote_move_micro_at_order_size": quote_move,
            "weighted_adverse_close_bp_from_signal": str(Fraction(quote_move * BASIS, weight)) if weight else None,
            "known_fee_micro": sum(fees), "fee_rows": len(fees),
            "fee_bp_of_signal_nominal": str(Fraction(sum(fees) * BASIS, sum(fee_base)))
            if len(fees) == len(chosen) and len(fee_base) == len(chosen) and sum(fee_base) else None,
            "fee_bp_of_executed_nominal": str(Fraction(sum(fees) * BASIS, sum(gross)))
            if len(fees) == len(chosen) and len(gross) == len(chosen) and sum(gross) else None,
        }
    return result
