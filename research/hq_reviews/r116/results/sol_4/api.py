"""Источник условной цены на выпуск и сессию панели S04."""

from datetime import date
from decimal import InvalidOperation
from fractions import Fraction
from functools import cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

UNKNOWN = "UNKNOWN"
SOURCES = ("cta", "anchor", "extra")


@cache
def shared_rules():
    path = Path(__file__).resolve().parents[2] / "rules.py"
    spec = spec_from_file_location("r116_shared_rules", path)
    if spec is None or spec.loader is None:
        raise ImportError("R116: не найден общий модуль правил")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _session_day(raw):
    day = date.fromisoformat(raw)
    if day.isoformat() != raw:
        raise ValueError("STOP требуется дата YYYY-MM-DD")


def basis_status(row):
    flag = row.get("basis_failure", "")
    if flag not in ("", "0", "1"):
        raise ValueError("STOP флаг единицы")
    if row["quote"] == "BASIS" or flag != "0":
        return UNKNOWN
    return "REQUIRES_RECONCILED_HOLDING"


def providers(decision, source):
    reason = decision["reason"]
    if reason == "PATH":
        main = "PATH"
    elif reason in ("CTA_GAP", "CTA_OVERLAP"):
        main = "CTA"
    elif reason == "VALUATION":
        main = "+".join(name.upper() for name in ("anchor", "extra") if source.get(name))
    else:
        main = UNKNOWN

    cta_first = "CTA" if decision["cta_first"] and source.get("cta") else main
    return main, cta_first


def explain(rows, source):
    """Вернуть точные оценки одной текущей акции с происхождением обеих версий."""
    if not isinstance(rows, (list, tuple)) or not isinstance(source, dict):
        raise ValueError("STOP ожидаются строки путей и словарь источника")

    try:
        for row in rows:
            _session_day(row["date"])
            _session_day(row["signal"])
            if int(row["issue"]) <= 0:
                raise ValueError("STOP номер выпуска")
        decision = shared_rules().decide(rows, source)
        main_provider, cta_provider = providers(decision, source)
        return {
            "main": Fraction(decision["main"]) if decision["main"] else None,
            "cta_first": Fraction(decision["cta_first"]) if decision["cta_first"] else None,
            "provider": main_provider,
            "cta_first_provider": cta_provider,
            "reason": decision["reason"],
            "aux_disagrees": bool(decision["aux_disagrees"]),
            "old_basis_by_signal": {row["signal"]: basis_status(row) for row in rows},
            "old_position_value": None,
            "execution_allowed": False,
        }
    except (AttributeError, InvalidOperation, KeyError, TypeError) as exc:
        raise ValueError("STOP неверная структура строк R116") from exc
