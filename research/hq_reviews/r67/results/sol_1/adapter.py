"""Датированный срез отметок и прежняя политика решений E и C"""

from decimal import Decimal, InvalidOperation
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any


HQ = Path(__file__).resolve().parents[3]
UNIVERSE_FIELDS = ("signal", "security_id", "active", "ordinal")
MARK_FIELDS = {
    *UNIVERSE_FIELDS, "universe_status", "nominal_mark_admitted", "admission", "mark_status", "mark_usd",
}


def load_module(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"нет загрузчика закрепленного модуля {name}")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


r64 = load_module("r67_previous_decision", HQ / "r64/results/sol_1/adapter.py")
policy = r64.policy


def usd_cents(value, key):
    """Проверить номинал в целых центах без округления"""
    try:
        cents = Fraction(Decimal(value)) * 100
    except (InvalidOperation, ValueError, TypeError, OverflowError):
        raise policy.Refusal("STOP", key, "цена не является конечной десятичной записью") from None
    policy.require(cents > 0 and cents.denominator == 1, key, "ожидается положительная цена в целых центах")
    return cents.numerator


def selected(rows, signal, file, fields):
    policy.require(isinstance(rows, list), file, "ожидается список строк")
    result = {}
    for raw in rows:
        row = policy.read_fields(raw, {"signal"}, file)
        if row["signal"] != signal:
            continue
        row = policy.read_fields(row, set(fields), file)
        sid = row["security_id"]
        key = f"{file}/{signal}/{sid}"
        policy.require(isinstance(sid, str) and sid and sid not in result, key, "пустой или повторный ключ выпуска")
        result[sid] = row
    return result


def signal_slice(signal, universe, marks) -> dict[str, Any]:
    """Сохранить известный состав, положить только допущенные условные отметки"""
    try:
        signal = policy.iso_day(signal, "signal")
        population = selected(universe, signal, "universe", UNIVERSE_FIELDS)
        roster = [{field: row[field] for field in UNIVERSE_FIELDS} for row in population.values()]
        r64.universe_at_signal(roster, signal)
        observed = selected(marks, signal, "marks", MARK_FIELDS)
        quotes = {}
        for sid, row in sorted(observed.items()):
            key = f"marks/{signal}/{sid}"
            policy.require(sid in population, key, "отметка вне состава сигнала")
            source = population[sid]
            policy.require((row["active"], row["ordinal"]) == (source["active"], source["ordinal"]), key,
                           "состав отметок расходится с датированным составом")
            flag = row["nominal_mark_admitted"]
            policy.require(flag in ("0", "1"), key, "неизвестный признак допуска отметки")
            if flag == "1":
                policy.require((row["universe_status"], row["admission"], row["mark_status"])
                               == ("PASS", "CONDITIONAL", "conditional_nominal_close"),
                               key, "признак допуска расходится со статусом цены")
                quotes[sid] = usd_cents(row["mark_usd"], f"{key}/mark_usd")
        return {"universe": roster, "marks_cents": quotes}
    except policy.Refusal as error:
        return dict(status=error.status, issues=[dict(key=error.key, reason=error.reason)])


def process(request: object) -> dict[str, Any]:
    """Сохранить контракт R64 и полную проверку востребованных цен"""
    return r64.process(request)
