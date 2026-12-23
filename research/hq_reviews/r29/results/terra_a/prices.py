"""Независимые входы цен R25 для проходов nominal и zero"""

import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime, time, timezone
from fractions import Fraction
from pathlib import Path


MARKS_PATH = "research/hq_reviews/r25/results/sol_1/output/marks.csv"
CLOSES_PATH = "research/hq_reviews/r25/results/terra_a/closes.csv"
MARKS_SHA256 = "5dd1d3919ec2fd43073d17f4f10ed49443ba1f8cd63fbf1e86f893a5569314d0"
CLOSES_SHA256 = "5d125888cf9cb727b0d84f33106d3b5416eae9c406d614465da19479f87c657d"
HEX256 = re.compile(r"[0-9a-f]{64}\Z")
SCHEMA = "r29.terra_a.price_build.v1"
COMMIT_FIELDS = ("schema", "path", "adjustment_bps", "multiplier", "marks_source_sha256",
                 "closes_source_sha256", "marks_sha256", "closes_sha256")
MARK_KEYS = ("signal", "security_id")
CLOSE_KEYS = ("signal", "date", "security_id")
MARK_FIELDS = (*MARK_KEYS, "active", "signal_at_utc", "next_session", "mark_usd",
               "admission", "nominal_mark_admitted", "mark_status")
CLOSE_FIELDS = (*CLOSE_KEYS, "source_rows", "source_status", "source_close_usd",
                "share_factor_from_anchor", "cash_failure", "basis_failure", "unit",
                "admissible", "admissible_close_usd", "reason")
_TOKEN = object()


class Stop(ValueError):
    """Остановка с известным ключом и зависимым действием"""

    def __init__(self, reason, *, key=None, action=""):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _canonical_date(value, label, key):
    try:
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("missing or padded date")
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("noncanonical date")
        return parsed
    except (ValueError, TypeError) as error:
        raise Stop(label + ": invalid date", key=key, action="validate_source") from error


def _key(row, names):
    if not isinstance(row, dict):
        raise Stop("invalid source row", action="validate_source")
    context = {name: row.get(name, "") for name in names if row.get(name, "")}
    values = tuple(row.get(name) for name in names)
    if any(not isinstance(value, str) or not value or value != value.strip() for value in values):
        raise Stop("missing or padded source key", key=context, action="validate_source")
    signal = _canonical_date(row["signal"], "signal", context)
    if not (date(2019, 12, 31) <= signal <= date(2020, 12, 30)):
        raise Stop("signal outside development period", key=context, action="validate_source")
    if "date" in names:
        day = _canonical_date(row["date"], "date", context)
        if not (signal < day <= date(2020, 12, 30)):
            raise Stop("price date outside window period", key=context, action="validate_source")
    return values


def _parse(raw, required, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames or []
        if not fields or len(fields) != len(set(fields)) or not set(required).issubset(fields):
            raise Stop(label + ": invalid header", action="validate_source")
        rows = list(reader)
        if any(None in row or any(not isinstance(value, str) for value in row.values()) for row in rows):
            raise Stop(label + ": malformed row", action="validate_source")
        return tuple(fields), rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": malformed CSV", action="validate_source") from error


def _csv_bytes(fields, rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def _number(value, key, field):
    try:
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("missing or padded price")
        number = Fraction(value)
        if number <= 0:
            raise ValueError("nonpositive price")
        return number
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid available price: " + field, key=key, action="transform_price") from error


def _multiply(value, factor, key, field):
    if value == "":
        return ""
    original = _number(value, key, field)
    adjusted = original * factor
    if adjusted <= 0:
        raise Stop("nonpositive adjusted price: " + field, key=key, action="transform_price")
    # При единичном коэффициенте сохраняется текст, но умножение выполнено
    return value if adjusted == original and factor == 1 else str(adjusted)


def _mark(row, factor):
    fields = MARK_FIELDS
    if any(name not in row for name in fields):
        raise Stop("incomplete mark row", key={k: row[k] for k in MARK_KEYS if k in row}, action="validate_source")
    _key(row, MARK_KEYS)
    key = {name: row[name] for name in MARK_KEYS}
    signal = _canonical_date(row["signal"], "signal", key)
    next_day = _canonical_date(row["next_session"], "next_session", key)
    if not (signal < next_day <= date(2020, 12, 30)):
        raise Stop("mark next session outside period", key=key, action="validate_source")
    try:
        stamp = datetime.fromisoformat(row["signal_at_utc"].replace("Z", "+00:00"))
        if stamp.utcoffset() is None or stamp.astimezone(timezone.utc) != datetime.combine(signal, time(23), timezone.utc):
            raise ValueError("wrong time")
    except (ValueError, TypeError, AttributeError) as error:
        raise Stop("invalid signal timestamp", key=key, action="validate_source") from error
    if row["active"] not in ("0", "1") or row["nominal_mark_admitted"] not in ("0", "1"):
        raise Stop("invalid mark flags", key=key, action="validate_source")
    if row["nominal_mark_admitted"] == "1":
        if row["admission"] != "CONDITIONAL" or row["mark_status"] != "conditional_nominal_close" or not row["mark_usd"]:
            raise Stop("contradictory admitted mark", key=key, action="validate_source")
    elif row["admission"] != "UNKNOWN" or not row["mark_status"]:
        raise Stop("contradictory unknown mark", key=key, action="validate_source")
    result = dict(row)
    result["mark_usd"] = _multiply(row["mark_usd"], factor, key, "mark_usd")
    return result


def _close(row, factor):
    if any(name not in row for name in CLOSE_FIELDS):
        raise Stop("incomplete close row", key={k: row[k] for k in CLOSE_KEYS if k in row}, action="validate_source")
    _key(row, CLOSE_KEYS)
    key = {name: row[name] for name in CLOSE_KEYS}
    status = row["admissible"]
    if status not in ("OK", "UNKNOWN") or row["unit"] != "USD":
        raise Stop("invalid close status or unit", key=key, action="validate_source")
    if status == "OK":
        if (row["source_rows"] != "1" or row["source_status"] != "conditional_nominal_vendor_close"
                or row["cash_failure"] != "false" or row["basis_failure"] != "false"
                or row["reason"] or not row["source_close_usd"] or not row["admissible_close_usd"]):
            raise Stop("contradictory admitted close", key=key, action="validate_source")
        try:
            if Fraction(row["share_factor_from_anchor"]) != 1:
                raise ValueError("unsupported factor")
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
            raise Stop("invalid admitted price basis", key=key, action="validate_source") from error
        if _number(row["source_close_usd"], key, "source_close_usd") != _number(row["admissible_close_usd"], key, "admissible_close_usd"):
            raise Stop("source and admitted close differ", key=key, action="validate_source")
    else:
        if row["admissible_close_usd"] or not row["reason"]:
            raise Stop("contradictory unknown close", key=key, action="validate_source")
        reason = row["reason"]
        if reason == "CASH_FAILURE":
            try:
                valid = (row["source_rows"] == "1" and row["source_status"] == "conditional_nominal_vendor_close"
                         and row["cash_failure"] == "true" and row["basis_failure"] == "false"
                         and bool(row["source_close_usd"]) and Fraction(row["share_factor_from_anchor"]) == 1)
            except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
                raise Stop("invalid cash candidate basis", key=key, action="validate_source") from error
            if not valid:
                raise Stop("contradictory cash candidate", key=key, action="validate_source")
        elif reason == "SOURCE_MISSING":
            if (row["source_rows"] != "0" or row["source_status"] or row["source_close_usd"] or
                    row["share_factor_from_anchor"] or row["cash_failure"] or row["basis_failure"]):
                raise Stop("contradictory missing source", key=key, action="validate_source")
        elif reason in ("UNSUPPORTED_QUOTE_STATUS;INVALID_PRICE", "UNSUPPORTED_QUOTE_STATUS;INVALID_PRICE;BASIS_FAILURE"):
            expected_basis = "true" if reason.endswith(";BASIS_FAILURE") else "false"
            if (row["source_rows"] != "1" or row["source_status"] != "unresolved_price_basis" or
                    row["source_close_usd"] or row["cash_failure"] != "false" or row["basis_failure"] != expected_basis):
                raise Stop("contradictory unsupported price basis", key=key, action="validate_source")
        else:
            raise Stop("unsupported unknown reason", key=key, action="validate_source")
    result = dict(row)
    for field in ("source_close_usd", "admissible_close_usd"):
        result[field] = _multiply(row[field], factor, key, field)
    return result


def _transform(rows, kind, factor):
    if kind not in ("marks", "closes") or not isinstance(factor, Fraction) or factor <= 0:
        raise Stop("invalid transform mode", action="transform_price")
    names = MARK_KEYS if kind == "marks" else CLOSE_KEYS
    method = _mark if kind == "marks" else _close
    seen = set()
    result = []
    for row in rows:
        key = _key(row, names)
        if key in seen:
            raise Stop("duplicate source key", key=dict(zip(names, key)), action="validate_source")
        seen.add(key)
        result.append(method(row, factor))
    return result


def synthetic_transform(row, *, kind, bps, origin):
    """Применить ненулевой коэффициент только к изолированному примеру"""
    if origin != "SYNTHETIC" or isinstance(bps, bool) or not isinstance(bps, int) or bps == 0:
        raise Stop("nonzero adjustment requires synthetic integer bps", action="synthetic_transform")
    factor = Fraction(1) + Fraction(bps, 10000)
    if factor <= 0:
        raise Stop("nonpositive synthetic factor", action="synthetic_transform")
    return _transform([row], kind, factor)[0]


def commitment(receipt):
    """Связать путь и исходные хеши с содержимым результата"""
    try:
        values = [receipt[name] for name in COMMIT_FIELDS]
        if any(not isinstance(value, str) or not value for value in values):
            raise ValueError("missing commitment field")
        raw = json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode("ascii")
        return _sha(raw)
    except (KeyError, TypeError, ValueError, UnicodeError) as error:
        raise Stop("invalid build receipt", action="verify_build_commitment") from error


class Dataset:
    """Снимок источников одного прохода без доступных изменяемых ссылок"""

    __slots__ = ("path", "marks_bytes", "closes_bytes", "_receipt", "_coverage", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("dataset is immutable", action="verify_build_commitment")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("dataset is immutable", action="verify_build_commitment")
        object.__delattr__(self, name)

    def __init__(self, token, path, marks_bytes, closes_bytes, receipt, coverage):
        if token is not _TOKEN:
            raise Stop("dataset was not built", action="verify_build_commitment")
        self.path = path
        self.marks_bytes = marks_bytes
        self.closes_bytes = closes_bytes
        self._receipt = tuple(receipt.items())
        self._coverage = tuple(tuple(row.items()) for row in coverage)
        self._sealed = True

    @property
    def receipt(self):
        return dict(self._receipt)

    @property
    def coverage(self):
        return [dict(row) for row in self._coverage]


def _load(root, relative, supplied, pinned):
    if not isinstance(supplied, str) or not HEX256.fullmatch(supplied) or supplied != pinned:
        raise Stop("source SHA not independently pinned: " + relative, action="verify_input_sha")
    try:
        root = Path(root).resolve()
    except (TypeError, ValueError, OSError) as error:
        raise Stop("invalid repository root", action="read_locked_input") from error
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise Stop("source outside repository", action="verify_input_sha")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Stop("source unavailable: " + relative, action="read_locked_input") from error
    if _sha(raw) != supplied:
        raise Stop("source SHA mismatch: " + relative, action="verify_input_sha")
    return raw


def build(root, path, *, trusted_marks_sha256, trusted_closes_sha256):
    """Заново прочитать оба исходника и построить отдельный проход"""
    if path not in ("nominal", "zero"):
        raise Stop("unsupported path", action="build_prices")
    source_marks = _load(root, MARKS_PATH, trusted_marks_sha256, MARKS_SHA256)
    source_closes = _load(root, CLOSES_PATH, trusted_closes_sha256, CLOSES_SHA256)
    mark_fields, mark_rows = _parse(source_marks, MARK_FIELDS, "marks")
    close_fields, close_rows = _parse(source_closes, CLOSE_FIELDS, "closes")
    factor = Fraction(1) + Fraction(0, 10000)
    # Оба набора проверяются, в zero умножается каждое имеющееся значение
    transformed_marks = _transform(mark_rows, "marks", factor)
    transformed_closes = _transform(close_rows, "closes", factor)
    marks_bytes = _csv_bytes(mark_fields, transformed_marks) if path == "zero" else source_marks
    closes_bytes = _csv_bytes(close_fields, transformed_closes) if path == "zero" else source_closes
    if marks_bytes != source_marks or closes_bytes != source_closes:
        raise Stop("zero factor changed source bytes", action="build_prices")
    mark_counts = Counter(row["nominal_mark_admitted"] for row in transformed_marks)
    close_counts = Counter(row["admissible"] for row in transformed_closes)
    mark_signals = {row["signal"] for row in transformed_marks}
    close_signals = {row["signal"] for row in transformed_closes}
    if (len(transformed_marks) != 490 or len(transformed_closes) != 10319 or
            mark_counts != {"1": 489, "0": 1} or close_counts != {"OK": 10276, "UNKNOWN": 43} or
            len(mark_signals) != 12 or mark_signals != close_signals):
        raise Stop("fixed source coverage differs", action="validate_source")
    by_mark, by_close = defaultdict(list), defaultdict(list)
    for row in transformed_marks:
        by_mark[row["signal"]].append(row)
    for row in transformed_closes:
        by_close[row["signal"]].append(row)
    coverage = []
    for signal in sorted(mark_signals):
        m, c = by_mark[signal], by_close[signal]
        coverage.append(dict(path=path, signal=signal, marks_count=len(m),
                             mark_ok=sum(row["nominal_mark_admitted"] == "1" for row in m),
                             mark_unknown=sum(row["nominal_mark_admitted"] == "0" for row in m),
                             mark_available=sum(bool(row["mark_usd"]) for row in m),
                             closes_count=len(c), close_ok=sum(row["admissible"] == "OK" for row in c),
                             close_unknown=sum(row["admissible"] == "UNKNOWN" for row in c),
                             close_raw_available=sum(bool(row["source_close_usd"]) for row in c),
                             close_admissible_available=sum(bool(row["admissible_close_usd"]) for row in c),
                             marks_sha256=_sha(_csv_bytes(mark_fields, m)), closes_sha256=_sha(_csv_bytes(close_fields, c))))
    receipt = dict(schema=SCHEMA, path=path, adjustment_bps="0", multiplier=str(factor),
                   marks_source_sha256=trusted_marks_sha256, closes_source_sha256=trusted_closes_sha256,
                   marks_sha256=_sha(marks_bytes), closes_sha256=_sha(closes_bytes),
                   mark_values=sum(bool(row["mark_usd"]) for row in transformed_marks),
                   source_close_values=sum(bool(row["source_close_usd"]) for row in transformed_closes),
                   admissible_close_values=sum(bool(row["admissible_close_usd"]) for row in transformed_closes))
    receipt["commitment_sha256"] = commitment(receipt)
    return Dataset(_TOKEN, path, marks_bytes, closes_bytes, receipt, coverage)
