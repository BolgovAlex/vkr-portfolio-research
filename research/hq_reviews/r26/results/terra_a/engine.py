"""Условное исполнение R26: только известные подачи и допущенные цены.

Вызывающий код проверяет происхождение цен, отметок и полноту описи остатков.
Доказательство денежного условия и его доверенный SHA передаются раздельно.
Этот модуль не подтверждает реальное исполнение заявки.
"""

import csv
import hashlib
import io
import json
import re
from collections import defaultdict
from datetime import date as Date, datetime, time, timezone
from fractions import Fraction
from pathlib import Path


PACKETS_SHA256 = "f8dd92f390074a0d50d26cefb2947a54945c5180584db5eb6396709edc45546f"
PACKET_FIELDS = ("model", "signal", "execution", "order_count", "orders_sha256")
ORDER_FIELDS = ("model", "signal", "execution", "security_id", "held_at_signal",
                "signed_order", "signal_mark_usd", "order_limit_usd")
KEY = ("signal", "date", "security_id")
MODELS = frozenset(("H", "B", "M"))
ROW_FIELDS = (*KEY, "source_rows", "source_status", "source_close_usd",
              "share_factor_from_anchor", "cash_failure", "basis_failure", "unit",
              "admissible", "admissible_close_usd", "reason")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")


class Stop(ValueError):
    """Противоречие данных или нарушение контракта, а не неизвестный исход."""


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _decimal(value):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise ValueError("missing or inexact number")
    try:
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise ValueError("invalid exact number") from error


def _positive(value):
    number = _decimal(value)
    if number <= 0:
        raise ValueError("nonpositive number")
    return number


def _integer(value):
    number = _decimal(value)
    if number.denominator != 1:
        raise ValueError("non-integer quantity")
    return number.numerator


def _day(value):
    if not _text(value):
        raise ValueError("missing date")
    day = Date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("noncanonical date")
    return day


def verify_packets(root, manifest_bytes, trusted_manifest_sha, orders):
    """Сверить независимо закрепленную опись, библиотеку R22 и все подачи."""
    if (not isinstance(manifest_bytes, bytes) or not isinstance(trusted_manifest_sha, str)
            or not HEX256.fullmatch(trusted_manifest_sha)
            or hashlib.sha256(manifest_bytes).hexdigest() != trusted_manifest_sha):
        raise Stop("untrusted or altered packet manifest")
    path = Path(root) / "research/hq_reviews/r22/packets.py"
    try:
        source = path.read_bytes()
    except OSError as error:
        raise Stop("packet verifier unavailable") from error
    if hashlib.sha256(source).hexdigest() != PACKETS_SHA256:
        raise Stop("packet verifier SHA mismatch")
    try:
        rows = csv.DictReader(io.StringIO(manifest_bytes.decode("utf-8"), newline=""))
        if tuple(rows.fieldnames or ()) != PACKET_FIELDS:
            raise Stop("invalid packet manifest header")
        packets = list(rows)
        if any(None in row or any(value is None for value in row.values()) for row in packets):
            raise Stop("invalid packet manifest row")
        if any(row["model"] not in MODELS for row in packets):
            raise Stop("unsupported packet model")
        namespace = {"__name__": "r26_trusted_r22_packets"}
        exec(compile(source, str(path), "exec"), namespace)
        namespace["verify"](packets, orders)
    except Stop:
        raise
    except (UnicodeError, csv.Error, KeyError, TypeError, ValueError, SyntaxError) as error:
        raise Stop("packet verification failed") from error
    return True


def _boolean(value):
    if value == "true":
        return True
    if value == "false":
        return False
    raise ValueError("invalid source flag")


CONFIRMATION_FIELDS = (*KEY, "status", "evidence_id", "source_sha256")


def confirmation_digest(confirmation):
    """SHA канонического JSON-массива шести полей, а не одного источника.

    В доверенный набор его помещает вызывающая сторона после проверки содержания
    и происхождения подтверждения. Сам SHA не удостоверяет истинность источника.
    """
    if not isinstance(confirmation, dict) or set(confirmation) != set(CONFIRMATION_FIELDS):
        raise ValueError("invalid confirmation fields")
    if any(not _text(confirmation[field]) for field in CONFIRMATION_FIELDS):
        raise ValueError("invalid confirmation value")
    if not HEX256.fullmatch(confirmation["source_sha256"]):
        raise ValueError("invalid source SHA")
    payload = json.dumps([confirmation[field] for field in CONFIRMATION_FIELDS],
                         ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


def _trusted_confirmation(confirmation, signal, day, security_id, hashes):
    if isinstance(hashes, (str, bytes)):
        return False
    try:
        digest = confirmation_digest(confirmation)
        is_trusted = digest in hashes
    except (ValueError, TypeError):
        return False
    return (is_trusted and confirmation["signal"] == signal
            and confirmation["date"] == day and confirmation["security_id"] == security_id
            and confirmation["status"] == "CONFIRMED")


class PriceBook:
    """Только допустимые R25 строки становятся основной ценой."""

    def __init__(self, rows):
        self.rows = defaultdict(list)
        self.invalid_key = False
        for row in rows:
            if not isinstance(row, dict) or any(not _text(row.get(k)) for k in KEY):
                self.invalid_key = True
                continue
            self.rows[tuple(row[k] for k in KEY)].append(row)

    def quote(self, signal, date, security_id, *, confirmation=None, trusted_evidence_hashes=()):
        result = dict(signal=signal, date=date, security_id=security_id, status="UNKNOWN",
                      value_usd=None, candidate_usd=None, source_status="", reason="")
        try:
            if _day(date) < _day(signal) or not _text(security_id):
                raise ValueError("invalid price key")
        except (ValueError, TypeError):
            return dict(result, status="STOP", reason="INVALID_PRICE_KEY")
        if self.invalid_key:
            return dict(result, status="STOP", reason="ROW_WITHOUT_COMPLETE_KEY")
        matching = self.rows.get((signal, date, security_id), [])
        if not matching:
            return dict(result, reason="SOURCE_ROW_MISSING")
        if len(matching) != 1:
            return dict(result, status="STOP", reason="DUPLICATE_PRICE_KEY")
        row = matching[0]
        if any(field not in row or row[field] is None for field in ROW_FIELDS):
            return dict(result, status="STOP", reason="INCOMPLETE_PRICE_ROW")
        result["source_status"] = row["source_status"]
        status = row["admissible"]
        if status == "UNKNOWN":
            if row["admissible_close_usd"] != "" or not _text(row["reason"]):
                return dict(result, status="STOP", reason="CONTRADICTORY_UNKNOWN_ROW")
            result["reason"] = row["reason"]
            if row["reason"] == "CASH_FAILURE":
                try:
                    candidate = _positive(row["source_close_usd"])
                    valid_source = (row["source_rows"] == "1"
                                    and row["source_status"] == "conditional_nominal_vendor_close"
                                    and _decimal(row["share_factor_from_anchor"]) == 1
                                    and _boolean(row["cash_failure"])
                                    and not _boolean(row["basis_failure"])
                                    and row["unit"] == "USD")
                except ValueError:
                    return dict(result, status="STOP", reason="INVALID_CASH_FAILURE_ROW")
                if not valid_source:
                    return dict(result, status="STOP", reason="CONTRADICTORY_CASH_FAILURE_ROW")
                if _trusted_confirmation(confirmation, signal, date, security_id,
                                         trusted_evidence_hashes):
                    result["candidate_usd"] = candidate
            return result
        if status != "OK":
            return dict(result, status="STOP", reason="INVALID_ADMISSION_STATUS")
        try:
            source = _positive(row["source_close_usd"])
            admitted = _positive(row["admissible_close_usd"])
            valid = (row["source_rows"] == "1"
                     and row["source_status"] == "conditional_nominal_vendor_close"
                     and _decimal(row["share_factor_from_anchor"]) == 1
                     and not _boolean(row["cash_failure"])
                     and not _boolean(row["basis_failure"])
                     and row["unit"] == "USD" and row["reason"] == ""
                     and source == admitted)
        except ValueError:
            return dict(result, status="STOP", reason="INVALID_ADMITTED_PRICE")
        if not valid:
            return dict(result, status="STOP", reason="CONTRADICTORY_ADMITTED_PRICE")
        return dict(result, status="OK", value_usd=admitted)


def gate(quote, held, pending_order, old_rights):
    """Отдельные зависимости подачи, исхода, оценки и старых прав."""
    try:
        held = None if held is None else _integer(held)
        pending_order = None if pending_order is None else _integer(pending_order)
        if held is not None and held < 0:
            raise ValueError("negative holding")
        if old_rights is not None and type(old_rights) is not bool:
            raise ValueError("rights must be bool or None")
        if not isinstance(quote, dict) or quote.get("status") not in ("OK", "UNKNOWN", "STOP"):
            raise ValueError("invalid quote")
    except ValueError as error:
        raise Stop("invalid gate input") from error
    status = quote["status"]
    if status == "OK":
        try:
            _positive(quote.get("value_usd"))
        except ValueError as error:
            raise Stop("invalid gate price") from error
    elif quote.get("value_usd") is not None:
        raise Stop("unadmitted gate price")
    price = {"OK": "PRICE_AVAILABLE", "UNKNOWN": "UNKNOWN", "STOP": "STOP"}[status]
    submission = ("UNKNOWN" if pending_order is None else
                  "NOT_REQUIRED" if pending_order == 0 else "SIGNAL_MARK_REQUIRED")
    execution = ("UNKNOWN" if pending_order is None else
                 "NOT_REQUIRED" if pending_order == 0 else price)
    if pending_order is None or held is None:
        valuation = "UNKNOWN"
    elif held == 0 and pending_order == 0:
        valuation = "NOT_REQUIRED"
    elif status != "OK":
        valuation = price
    elif pending_order != 0:
        valuation = "DEPEND_ON_FILL"
    else:
        valuation = "PRICE_AVAILABLE"
    rights = ("UNKNOWN" if old_rights is None else
              "SEPARATE_RIGHTS_CHECK" if old_rights else "NO_OLD_RIGHTS")
    return dict(submission=submission, execution=execution, valuation=valuation, old_rights=rights)


def _missing(mapping, fields):
    return not isinstance(mapping, dict) or any(mapping.get(field) in (None, "") for field in fields)


def execute_order(order, holding, mark, next_session, quote, *, inventory_complete, mark_verified=False):
    """Условный полный исход либо отказ по готовой заявке, без будущих данных подачи.

    Все известные противоречия проверяются даже при других отсутствующих данных.
    Полноту описи для нулевого остатка подтверждает вызывающая сторона.
    mark_verified=True - отдельная аттестация вызывающим допуска именно этой
    шестипольной отметки R21; ключ, время, цену и календарь модуль сверяет сам.
    """
    if not isinstance(order, dict) or any(not _text(order.get(k)) for k in ORDER_FIELDS[:4]):
        raise Stop("order has no complete key")
    if order["model"] not in MODELS:
        raise Stop("unsupported order model")
    if type(inventory_complete) is not bool or type(mark_verified) is not bool:
        raise Stop("inventory and mark attestations must be bool")
    result = {key: order[key] for key in ORDER_FIELDS[:4]}
    result.update(archived_fill="", fill_price_usd="", commission_usd="",
                  status="UNKNOWN", reason="")
    missing = []

    try:
        signal_day = _day(order["signal"])
        execution_day = _day(order["execution"])
        if execution_day <= signal_day:
            raise Stop("execution not after signal")
        numeric_order = {}
        for name, parse in (("held_at_signal", _integer), ("signed_order", _integer),
                            ("signal_mark_usd", _positive), ("order_limit_usd", _decimal)):
            value = order.get(name)
            if value is None or value == "":
                missing.append("ORDER_FIELDS_MISSING")
            else:
                numeric_order[name] = parse(value)
        target_held = numeric_order.get("held_at_signal")
        amount = numeric_order.get("signed_order")
        signal_mark = numeric_order.get("signal_mark_usd")
        limit = numeric_order.get("order_limit_usd")
        if ((target_held is not None and target_held < 0)
                or (amount is not None and amount == 0)
                or (limit is not None and limit < 0)):
            raise Stop("invalid order or holding quantity")
        if (target_held is not None and amount is not None
                and amount < 0 and -amount > target_held):
            raise Stop("order oversells declared holding")
        if amount is not None and signal_mark is not None and limit is not None:
            cents = (105 if amount > 0 else 95) * signal_mark
            boundary = (cents.numerator // cents.denominator if amount > 0 else
                        -((-cents.numerator) // cents.denominator))
            if limit != Fraction(boundary, 100):
                raise Stop("order limit differs from R22 boundary")
        quantity = None
        if not isinstance(holding, dict):
            missing.append("HOLDING_MISSING")
        else:
            for name in ("model", "signal", "security_id"):
                if holding.get(name) in (None, ""):
                    missing.append("HOLDING_KEY_MISSING")
                elif holding[name] != order[name]:
                    raise Stop("holding key mismatch")
            if holding.get("held_shares") in (None, ""):
                missing.append("HOLDING_MISSING")
            else:
                quantity = _integer(holding["held_shares"])
                if quantity < 0 or (target_held is not None and quantity != target_held):
                    raise Stop("holding contradicts order")
                if quantity == 0 and not inventory_complete:
                    missing.append("ZERO_HOLDING_WITHOUT_COMPLETE_INVENTORY")
                if amount is not None and amount < 0 and -amount > quantity:
                    raise Stop("oversell")
            if holding.get("mark_usd") in (None, ""):
                missing.append("HOLDING_MARK_MISSING")
            elif signal_mark is not None and _positive(holding["mark_usd"]) != signal_mark:
                raise Stop("holding mark contradicts order")
            else:
                _positive(holding["mark_usd"])
        if not next_session:
            missing.append("CALENDAR_MISSING")
        elif _day(next_session) != execution_day:
            raise Stop("next session mismatch")
        if not isinstance(mark, dict):
            missing.append("SIGNAL_MARK_MISSING")
        else:
            for name in ("signal", "security_id"):
                if mark.get(name) in (None, ""):
                    missing.append("SIGNAL_MARK_KEY_MISSING")
                elif mark[name] != order[name]:
                    raise Stop("mark key mismatch")
            if mark.get("next_session") in (None, ""):
                missing.append("MARK_CALENDAR_MISSING")
            elif _day(mark["next_session"]) != execution_day:
                raise Stop("mark next session mismatch")
            if "source_next_session" in mark:
                if not mark["source_next_session"]:
                    missing.append("SOURCE_CALENDAR_MISSING")
                elif _day(mark["source_next_session"]) != execution_day:
                    raise Stop("source calendar mismatch")
            if mark.get("signal_at_utc") in (None, ""):
                missing.append("SIGNAL_TIME_MISSING")
            else:
                timestamp = datetime.fromisoformat(mark["signal_at_utc"].replace("Z", "+00:00"))
                if (timestamp.utcoffset() is None or timestamp.astimezone(timezone.utc)
                        != datetime.combine(signal_day, time(23), timezone.utc)):
                    raise Stop("wrong signal UTC")
            if mark.get("mark_usd") in (None, ""):
                missing.append("SIGNAL_MARK_MISSING")
            elif signal_mark is not None and _positive(mark["mark_usd"]) != signal_mark:
                raise Stop("mark differs from order")
            else:
                _positive(mark["mark_usd"])
            active = mark.get("active")
            if active in (None, ""):
                missing.append("ACTIVE_STATUS_MISSING")
            elif active not in ("0", "1"):
                raise Stop("invalid active flag")
            elif amount is not None and amount > 0 and active == "0":
                raise Stop("buying inactive security")
            admission = {"admission": "CONDITIONAL", "nominal_mark_admitted": "1",
                         "mark_status": "conditional_nominal_close"}
            if any(field in mark for field in admission):
                if any(mark.get(field) != expected for field, expected in admission.items()):
                    missing.append("SIGNAL_MARK_NOT_ADMITTED")
            elif not mark_verified:
                missing.append("SIGNAL_MARK_NOT_ADMITTED")
        price = None
        if quote is None:
            missing.append("EXECUTION_PRICE_MISSING")
        else:
            if not isinstance(quote, dict) or any(quote.get(k) != value for k, value in
                    (("signal", order["signal"]), ("date", order["execution"]),
                     ("security_id", order["security_id"]))):
                raise Stop("execution quote key mismatch")
            if quote.get("status") == "STOP":
                raise Stop("invalid execution price row")
            if quote.get("status") == "UNKNOWN":
                if quote.get("value_usd") is not None:
                    raise Stop("UNKNOWN quote has a main price")
                missing.append("EXECUTION_PRICE_UNKNOWN")
            elif quote.get("status") == "OK":
                price = _positive(quote.get("value_usd"))
            else:
                raise Stop("invalid quote status")
    except (ValueError, TypeError, AttributeError) as error:
        if isinstance(error, Stop):
            raise
        raise Stop("invalid order, state, calendar, signal or price") from error
    if missing:
        return dict(result, reason=";".join(dict.fromkeys(missing)))
    if (amount > 0 and price > limit) or (amount < 0 and price < limit):
        return dict(result, archived_fill=0, commission_usd=Fraction(0), status="REJECT",
                    reason="OUTSIDE_LIMIT")
    commission = abs(amount) * price * Fraction(3, 10000)
    return dict(result, archived_fill=amount, fill_price_usd=price, commission_usd=commission,
                status="FULL", reason="")


def validate_observed(order, result):
    """Частичный ненулевой исход и неправильный знак нарушают условную модель."""
    try:
        amount = _integer(order["signed_order"])
        if amount == 0:
            raise ValueError("zero order")
        fill = result["archived_fill"]
        if fill in (None, ""):
            return True
        fill = _integer(fill)
        if fill not in (0, amount):
            raise ValueError("partial fill or wrong sign")
    except (KeyError, TypeError, ValueError) as error:
        raise Stop("invalid observed fill") from error
    return True
