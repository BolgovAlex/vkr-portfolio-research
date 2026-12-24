"""Проверка условного остатка на сохраненных продажах R25"""

import hashlib
import importlib.util
import sys
from datetime import date
from fractions import Fraction
from pathlib import Path


ROOT = Path(__file__).resolve().parents[5]
ARCHIVE = "research/hq_reviews/r31/results/terra_a/archive_check.py"
PRIOR_SENSITIVITY = "research/hq_reviews/r31/results/terra_a/sensitivity.py"
PINS = {
    ARCHIVE: "cb8d9e033eb4fb0642b32feb6556de1c874a08488fb703f7c96f7c3610af4324",
    PRIOR_SENSITIVITY: "2327997b30f78a4a181d55e525f8ddfdcf5eb1c078faeb9d1553502821e4b43c",
}
TRADE = ("model", "signal", "execution", "security_id")
FIELDS = (*TRADE, "symbol", "held_at_signal", "signed_order", "test_fill_fraction", "mark_status",
          "price_status", "mark_usd", "close_usd", "limit_cents", "integer_residual", "continuous_residual",
          "integer_first_zero", "eligible_opportunities", "position_effect", "source_order_status",
          "source_reference_check", "check", "reason", "scope", "authorization", "last_accepted_date")


class Stop(ValueError):
    """Остановить архивную сверку с датированным ключом"""

    def __init__(self, reason, *, key=None, action="short_check"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _require(condition, reason, *, key=None, action="short_check"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def _read_pinned(read, path):
    raw = read(path)
    _require(isinstance(raw, bytes) and hashlib.sha256(raw).hexdigest() == PINS[path],
             "module SHA mismatch", key={"path": path}, action="verify_module")
    try:
        actual = (ROOT / path).read_bytes()
    except OSError as error:
        raise Stop("module unavailable", key={"path": path}, action="verify_module") from error
    _require(actual == raw, "module differs from independently checked bytes", key={"path": path}, action="verify_module")
    return raw


def _load(path, raw, prefix):
    digest = hashlib.sha256(str(path).encode("utf-8") + b"\0" + raw).hexdigest()
    name = prefix + digest
    cached = sys.modules.get(name)
    if cached is not None:
        _require(getattr(cached, "_source_sha256", None) == hashlib.sha256(raw).hexdigest()
                 and getattr(cached, "__file__", "") == str(path), "module cache differs", action="verify_module")
        return cached
    spec = importlib.util.spec_from_file_location(name, path)
    _require(spec is not None and spec.loader is not None, "module loader unavailable", action="verify_module")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        exec(compile(raw, str(path), "exec"), module.__dict__)
        module._source_sha256 = hashlib.sha256(raw).hexdigest()
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def _local_simulator():
    path = Path(__file__).resolve().with_name("residual.py")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Stop("local residual module unavailable", action="verify_module") from error
    return _load(path, raw, "_r32_terra_a_short_residual_")


def _integer(value, key):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise Stop("missing or inexact quantity", key=key, action="verify_quantity")
    try:
        number = Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid quantity", key=key, action="verify_quantity") from error
    _require(number.denominator == 1, "quantity is not integer", key=key, action="verify_quantity")
    return number.numerator


def _date(value, key):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError("noncanonical")
    except (ValueError, TypeError) as error:
        raise Stop("invalid date", key=key, action="verify_date") from error
    return result


def _evaluate(row, simulate):
    """Проверить одну сохраненную продажу с отдельной тестовой долей"""
    key = {name: row.get(name, "") for name in TRADE}
    _require(all(isinstance(value, str) and value and value.strip() == value for value in key.values())
             and key["model"] in ("H", "B", "M"), "invalid archive key", key=key, action="verify_archive")
    _require(date(2019, 12, 31) <= _date(key["signal"], key) < _date(key["execution"], key) <= date(2020, 12, 30),
             "archive date outside development", key=key, action="verify_date")
    _require(row.get("scope") == "TEST_ONLY" and row.get("authorization") == "NOT_GRANTED",
             "archive scope or authorization differs", key=key, action="verify_archive")
    held = _integer(row.get("held_at_signal"), key)
    signed = _integer(row.get("signed_order"), key)
    _require(held > 0 and signed < 0 and -signed <= held, "invalid sale quantity", key=key, action="verify_quantity")
    fraction = Fraction(-signed, held)
    mark_status, price_status = row.get("mark_status"), row.get("price_status")
    _require(mark_status in ("CONDITIONAL", "UNKNOWN") and price_status in ("CONDITIONAL", "UNKNOWN"),
             "invalid source status", key=key, action="verify_source")
    _require(row.get("order_status") in ("FULL", "REJECT", "UNKNOWN"), "invalid source order status",
             key=key, action="verify_source")
    result = {**key, "symbol": row.get("symbol", ""), "held_at_signal": held, "signed_order": signed,
              "test_fill_fraction": str(fraction), "mark_status": mark_status, "price_status": price_status,
              "mark_usd": row.get("mark_usd", ""), "close_usd": row.get("close_usd", ""),
              "limit_cents": row.get("limit_cents", ""), "integer_residual": "", "continuous_residual": "",
              "integer_first_zero": "", "eligible_opportunities": "", "position_effect": "UNKNOWN",
              "source_order_status": row.get("order_status", ""), "source_reference_check": row.get("reference_check", ""),
              "check": "UNKNOWN", "reason": "MARK_OR_FIRST_CLOSE_UNKNOWN", "scope": "TEST_ONLY",
              "authorization": "NOT_GRANTED", "last_accepted_date": "UNKNOWN"}
    if mark_status == "UNKNOWN":
        _require(not row.get("mark_usd") and not row.get("limit_cents"), "UNKNOWN mark has value", key=key, action="verify_mark")
    if price_status == "UNKNOWN":
        _require(not row.get("close_usd"), "UNKNOWN close has value", key=key, action="verify_price")
    if "UNKNOWN" in (mark_status, price_status):
        _require(row.get("order_status") == "UNKNOWN" and row.get("reference_check") == "NOT_COMPARABLE",
                 "source outcome contradicts UNKNOWN", key=key, action="verify_source")
        return result
    cents = _integer(row.get("limit_cents"), key)
    _require(cents >= 0 and row.get("mark_usd") and row.get("close_usd"), "incomplete admitted price", key=key, action="verify_price")
    opportunity = {"date": key["execution"], "price_usd": str(row["close_usd"]), "limit_cents": cents,
                   "price_status": "CONDITIONAL"}
    try:
        simulated = simulate(held, fraction, [opportunity], 0)
    except ValueError as error:
        raise Stop(getattr(error, "reason", str(error)), key=key, action="simulate_short") from error
    _require(isinstance(simulated, dict) and simulated.get("status") in ("CONDITIONAL", "UNKNOWN"),
             "invalid residual response", key=key, action="simulate_short")
    if simulated["status"] == "UNKNOWN":
        result["reason"] = "RESIDUAL_UNKNOWN"
        return result
    actual = simulated.get("integer_residual")
    _require(type(actual) is int and actual >= 0, "invalid integer residual", key=key, action="simulate_short")
    try:
        continuous = Fraction(simulated["continuous_residual"])
    except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid continuous residual", key=key, action="simulate_short") from error
    _require(simulated.get("eligible_opportunities") == 1 and actual == held + signed
             and continuous == Fraction(actual), "saved residual differs", key=key, action="compare_archive")
    _require(row.get("order_status") == "FULL" and row.get("reference_check") == "PASS"
             and _integer(row.get("modeled_fill"), key) == signed
             and _integer(row.get("modeled_residual_shares"), key) == actual,
             "saved conditional fill differs", key=key, action="compare_archive")
    effect = "FULL_POSITION_EXIT" if actual == 0 else "PARTIAL_POSITION_SALE"
    _require(row.get("position_effect") == effect, "position effect differs", key=key, action="compare_archive")
    first_zero = simulated.get("integer_first_zero") or ""
    _require(first_zero == (key["execution"] if actual == 0 else ""), "first zero date differs", key=key, action="compare_archive")
    result.update(integer_residual=actual, continuous_residual=str(continuous), integer_first_zero=first_zero,
                  eligible_opportunities=1, position_effect=effect, check="PASS", reason="CONDITIONAL_SAVED_SALE")
    return result


def build(read):
    """Проверить 14 сохраненных продаж без новой торговой подачи"""
    archive = _read_pinned(read, ARCHIVE)
    _read_pinned(read, PRIOR_SENSITIVITY)
    module = _load(ROOT / ARCHIVE, archive, "_r32_terra_a_short_archive_")
    simulator = _local_simulator()
    saved = module.build(read)
    result = [_evaluate(row, simulator.simulate) for row in saved]
    keys = [tuple(row[name] for name in TRADE) for row in result]
    _require(len(result) == 14 and len(set(keys)) == 14, "saved sale coverage differs", action="verify_archive")
    return result
