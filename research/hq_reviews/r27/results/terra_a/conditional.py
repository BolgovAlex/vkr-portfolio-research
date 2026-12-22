"""Отдельный условный кандидат цены при доказанном денежном условии.

Хеши файлов и записей связывают переданные сведения, но не подтверждают их
истинность. Доверенный digest доказательства задается вызывающей стороной
после проверки первоисточника. Реальные подтверждения модуль не создает.
"""

import csv
import hashlib
import io
import json
import re
from datetime import date
from fractions import Fraction


KEY = ("signal", "date", "security_id")
ALLOWED = frozenset({
    ("2020-05-29", "2020-06-12", "CUSIP.58933Y105"),
    ("2020-11-30", "2020-12-14", "CUSIP.58933Y105"),
    ("2020-09-30", "2020-10-08", "CUSIP.00206R102"),
})
PRICE_FIELDS = (*KEY, "source_rows", "source_status", "source_close_usd",
                "share_factor_from_anchor", "cash_failure", "basis_failure",
                "unit", "admissible", "admissible_close_usd", "reason")
CONDITION_FIELDS = (*KEY, "symbol", "price", "event", "cause", "date_status",
                    "candidate_usd", "planned", "alternative", "source_action")
PROOF_FIELDS = (*KEY, "price_file_sha256", "conditions_file_sha256",
                "price_row_sha256", "conditions_row_sha256", "source_close_usd",
                "event_date", "event_amount_usd", "event_unit", "planned_date",
                "status", "evidence_id")
HASH_FIELDS = ("price_file_sha256", "conditions_file_sha256", "price_row_sha256",
               "conditions_row_sha256")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")


class Stop(ValueError):
    """Непроверенный файл, неоднозначный ключ или неверный контракт."""


def _text(value):
    return isinstance(value, str) and bool(value) and value == value.strip()


def _date(value):
    if not _text(value):
        raise ValueError("empty date")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("noncanonical date")
    return parsed


def _key(row):
    if not isinstance(row, dict) or any(not _text(row.get(name)) for name in KEY):
        raise ValueError("incomplete key")
    _date(row["signal"])
    _date(row["date"])
    return tuple(row[name] for name in KEY)


def _positive(value):
    if not _text(value):
        raise ValueError("missing exact number")
    number = Fraction(value)
    if number <= 0:
        raise ValueError("nonpositive number")
    return number


def row_digest(row):
    """SHA полной CSV-строки: JSON-объект с отсортированными именами полей."""
    if (not isinstance(row, dict) or not row
            or any(not isinstance(k, str) or not isinstance(v, str) for k, v in row.items())):
        raise ValueError("invalid row")
    encoded = json.dumps(row, sort_keys=True, ensure_ascii=True,
                         separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def proof_digest(proof):
    """SHA точной записи условия, независимо закрепляемый вызывающей стороной."""
    if not isinstance(proof, dict) or set(proof) != set(PROOF_FIELDS):
        raise ValueError("invalid proof fields")
    if any(not _text(proof.get(field)) for field in PROOF_FIELDS):
        raise ValueError("invalid proof value")
    if any(not HEX256.fullmatch(proof[field]) for field in HASH_FIELDS):
        raise ValueError("invalid source or row SHA")
    _key(proof)
    _date(proof["event_date"])
    _date(proof["planned_date"])
    _positive(proof["source_close_usd"])
    _positive(proof["event_amount_usd"])
    encoded = json.dumps([proof[field] for field in PROOF_FIELDS], ensure_ascii=True,
                         separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _sha(data, expected, label):
    if not isinstance(data, bytes) or not isinstance(expected, str) or not HEX256.fullmatch(expected):
        raise Stop(label + " missing bytes or trusted SHA")
    if hashlib.sha256(data).hexdigest() != expected:
        raise Stop(label + " SHA mismatch")


def _index(data, fields, label):
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig"), newline=""))
        headers = reader.fieldnames
        if (not headers or len(headers) != len(set(headers))
                or not set(fields).issubset(headers)):
            raise ValueError("missing or duplicate headers")
        result = {}
        for row in reader:
            if None in row or any(not isinstance(value, str) for value in row.values()):
                raise ValueError("incomplete row")
            key = _key(row)
            if key in result:
                raise ValueError("duplicate key " + repr(key))
            result[key] = row
        return result
    except (UnicodeError, csv.Error, KeyError, TypeError, ValueError) as error:
        raise Stop(label + ": " + str(error)) from error


class ConditionalBook:
    """Условные варианты для двух событий MRK и одного события T."""

    def __init__(self, price_csv_bytes, trusted_price_sha256,
                 conditions_csv_bytes, trusted_conditions_sha256):
        # Оба SHA из независимой описи проверяются до разбора любого CSV
        _sha(price_csv_bytes, trusted_price_sha256, "price")
        _sha(conditions_csv_bytes, trusted_conditions_sha256, "conditions")
        self.price_sha256 = trusted_price_sha256
        self.conditions_sha256 = trusted_conditions_sha256
        self.prices = _index(price_csv_bytes, PRICE_FIELDS, "price")
        self.conditions = _index(conditions_csv_bytes, CONDITION_FIELDS, "conditions")

    def assess(self, signal, date, security_id, *, proof=None, trusted_proof_sha256=()):
        """Вернуть UNKNOWN базы и необязательный отдельный условный кандидат.

        Набор trusted_proof_sha256 должен приходить отдельно от proof. Его
        пополнение означает, что вызывающая сторона проверила первоисточник,
        дату, сумму и единицу именно для данного события. Кандидат не является
        основной ценой или разрешением на исполнение заявки.
        """
        try:
            key = _key(dict(zip(KEY, (signal, date, security_id))))
        except (ValueError, TypeError) as error:
            raise Stop("invalid requested key") from error
        result = dict(zip(KEY, key), base_status="UNKNOWN", conditional_status="UNKNOWN",
                      conditional_candidate_usd=None, reason="")
        price = self.prices.get(key)
        condition = self.conditions.get(key)
        if price is None or condition is None:
            return dict(result, reason="SOURCE_ROW_MISSING")
        if price["admissible"] != "UNKNOWN" or condition["price"] != "UNKNOWN":
            raise Stop("conditional path requires original UNKNOWN price")
        if (price["basis_failure"] == "true" or "BASIS_FAILURE" in price["reason"]
                or price["source_status"] == "unresolved_price_basis"):
            return dict(result, reason="UNRESOLVED_PRICE_BASIS")
        if key not in ALLOWED:
            return dict(result, reason="NO_CONDITIONAL_RULE")
        expected_symbol = "MRK" if key[2] == "CUSIP.58933Y105" else "T"
        try:
            close = _positive(price["source_close_usd"])
            _positive(condition["candidate_usd"])
            factor = Fraction(price["share_factor_from_anchor"])
            _date(condition["planned"])
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
            raise Stop("invalid price or cash condition") from error
        if not (price["source_rows"] == "1"
                and price["source_status"] == "conditional_nominal_vendor_close"
                and factor == 1 and price["cash_failure"] == "true"
                and price["basis_failure"] == "false" and price["unit"] == "USD"
                and price["admissible_close_usd"] == "" and price["reason"] == "CASH_FAILURE"
                and condition["event"] == "STOP" and condition["cause"] == "CASH_FAILURE"
                and condition["source_action"] == "STOP"
                and condition["symbol"] == expected_symbol and _text(condition["date_status"])):
            raise Stop("contradictory price or cash condition")
        if isinstance(trusted_proof_sha256, (str, bytes)):
            raise Stop("trusted proof hashes must be a separate collection")
        try:
            trusted = frozenset(trusted_proof_sha256)
        except TypeError as error:
            raise Stop("invalid trusted proof collection") from error
        if any(not isinstance(value, str) or not HEX256.fullmatch(value) for value in trusted):
            raise Stop("invalid trusted proof SHA")
        if proof is None:
            return dict(result, reason="EXTERNAL_CONFIRMATION_REQUIRED")
        try:
            digest = proof_digest(proof)
        except (ValueError, TypeError, ZeroDivisionError, OverflowError):
            return dict(result, reason="UNTRUSTED_OR_INVALID_CONFIRMATION")
        if digest not in trusted:
            return dict(result, reason="UNTRUSTED_OR_INVALID_CONFIRMATION")
        required = dict(zip(KEY, key), price_file_sha256=self.price_sha256,
                        conditions_file_sha256=self.conditions_sha256,
                        price_row_sha256=row_digest(price),
                        conditions_row_sha256=row_digest(condition),
                        source_close_usd=price["source_close_usd"], event_date=date,
                        event_amount_usd=condition["candidate_usd"], event_unit="USD/share",
                        planned_date=condition["planned"], status="CONFIRMED")
        if any(proof[name] != value for name, value in required.items()):
            return dict(result, reason="CONFIRMATION_DOES_NOT_MATCH_SOURCE")
        return dict(result, conditional_status="CONDITIONAL_ONLY",
                    conditional_candidate_usd=close, reason="CALLER_ATTESTED_CONDITION")
