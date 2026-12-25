"""Единственный закрепленный вход R35 Terra A"""

import csv
import hashlib
import io
from fractions import Fraction
from pathlib import Path


LIMITS = "research/hq_reviews/r35/inputs/limits.csv"
LIMITS_SHA = "8d5507e1d7486bbbfc517ff403f9f5aaa90a81ee486ec4d0e1af3a90f4b20e84"
FIELDS = ("model", "signal", "security_id", "symbol", "shares", "mark_usd", "sell_limit_cents", "authorization")


class Stop(ValueError):
    """Остановка с известным ключом и причиной"""

    def __init__(self, reason, *, key=None, action="read_limits"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def require(condition, reason, *, key=None, action="read_limits"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def positive_integer(value, label, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal() and
            str(int(value)) == value and int(value) > 0, label + ": invalid positive integer", key=key,
            action="validate_limits")
    return int(value)


def parse_limits(raw):
    """Проверить поля и ключи без подстановки нулей"""
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        require(tuple(reader.fieldnames or ()) == FIELDS, "invalid limits header", action="validate_limits")
        source = list(reader)
    except (UnicodeError, csv.Error) as error:
        raise Stop("malformed limits CSV", action="validate_limits") from error
    require(source, "empty limits CSV", action="validate_limits")
    output, seen = [], set()
    for row in source:
        require(None not in row and all(isinstance(value, str) for value in row.values()),
                "malformed limits row", action="validate_limits")
        key = {field: row[field] for field in ("model", "signal", "security_id")}
        require(all(value and value == value.strip() for value in key.values()) and
                row["model"] in ("H", "B", "M") and row["signal"] == "2020-02-28",
                "invalid model, signal or security", key=key, action="validate_limits")
        identity = tuple(key.values())
        require(identity not in seen, "duplicate limits key", key=key, action="validate_limits")
        seen.add(identity)
        require(row["symbol"] and row["symbol"] == row["symbol"].strip(), "invalid symbol", key=key,
                action="validate_limits")
        require(row["authorization"] == "NOT_GRANTED", "authorization changed", key=key, action="validate_limits")
        quantity = positive_integer(row["shares"], "shares", key)
        limit_cents = positive_integer(row["sell_limit_cents"], "sell limit", key)
        try:
            mark = Fraction(row["mark_usd"])
        except (ValueError, TypeError, ZeroDivisionError) as error:
            raise Stop("invalid signal mark", key=key, action="validate_limits") from error
        require(row["mark_usd"] == row["mark_usd"].strip() and mark > 0, "invalid signal mark", key=key,
                action="validate_limits")
        output.append({**row, "shares": quantity, "sell_limit_cents": limit_cents, "mark_value": mark})
    return output


def read_limits(root):
    """Прочитать только указанный файл данных и проверить SHA-256"""
    root = Path(root).resolve()
    path = (root / LIMITS).resolve()
    require(path.is_relative_to(root), "limits path escapes root", key={"path": LIMITS})
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Stop("limits input unavailable", key={"path": LIMITS}) from error
    require(hashlib.sha256(raw).hexdigest() == LIMITS_SHA, "limits SHA mismatch", key={"path": LIMITS})
    return parse_limits(raw)
