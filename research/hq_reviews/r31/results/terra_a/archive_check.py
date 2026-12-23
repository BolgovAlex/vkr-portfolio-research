"""Проверка сохраненных продаж R25 без создания заявок или рыночного исполнения"""

import csv
import hashlib
import io
import types
from datetime import date, datetime, timezone
from fractions import Fraction
from pathlib import Path


def _sensitivity():
    path = Path(__file__).resolve().with_name("sensitivity.py")
    source = path.read_bytes()
    module = types.ModuleType("r31_terra_a_archive_sensitivity")
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


sensitivity = _sensitivity()
ORDERS = "research/hq_reviews/r25/pilot/nominal/full/orders.csv"
FILLS = "research/hq_reviews/r25/pilot/nominal/full/fills.csv"
PINS = {
    ORDERS: "dbf96b73b58e0f718c20748c8437eec77664aa2057845d32fdc868dcd489af50",
    FILLS: "0eb2b72c9f9d72b345ce0403dbc4ec26dc58afacee5b8ac12013583ea4070fb3",
    sensitivity.MARKS: sensitivity.PINS[sensitivity.MARKS],
    sensitivity.CLOSES: sensitivity.PINS[sensitivity.CLOSES],
    sensitivity.WINDOWS: sensitivity.PINS[sensitivity.WINDOWS],
    sensitivity.SESSIONS: sensitivity.PINS[sensitivity.SESSIONS],
}
TRADE = ("model", "signal", "execution", "security_id")
FIELDS = (
    *TRADE, "symbol", "active", "held_at_signal", "signed_order", "mark_status", "price_status", "mark_usd",
    "close_usd", "limit_cents", "last_full_bp", "first_not_full_bp", "price_at_last_full", "price_at_first_not_full",
    "order_status", "modeled_fill", "modeled_fill_price_usd", "modeled_commission_usd", "modeled_residual_shares",
    "position_effect", "reference_check", "scope", "authorization", "reason", "last_accepted_date",
)


class Stop(ValueError):
    """Остановка с датированным ключом и причиной"""

    def __init__(self, reason, *, key=None, action="archive_check"):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _require(condition, reason, *, key=None, action="archive_check"):
    if not condition:
        raise Stop(reason, key=key, action=action)


def _read(read, path):
    raw = read(path)
    _require(isinstance(raw, bytes) and hashlib.sha256(raw).hexdigest() == PINS[path],
             "input SHA mismatch", key={"path": path}, action="verify_source")
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        _require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames),
                 "invalid CSV header", key={"path": path}, action="verify_source")
        rows = list(reader)
        _require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                 "malformed CSV", key={"path": path}, action="verify_source")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop("invalid CSV", key={"path": path}, action="verify_source") from error


def _index(rows, fields):
    result = {}
    for row in rows:
        try:
            key = tuple(row[name] for name in fields)
        except KeyError as error:
            raise Stop("missing key field", action="verify_source") from error
        _require(all(value and value == value.strip() for value in key), "missing or padded key", action="verify_source")
        _require(key not in result, "duplicate key", key=dict(zip(fields, key)), action="verify_source")
        result[key] = row
    return result


def _fraction(value, *, positive=False):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise Stop("missing or inexact number", action="verify_number")
    try:
        result = Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise Stop("invalid exact number", action="verify_number") from error
    if positive and result <= 0:
        raise Stop("nonpositive number", action="verify_number")
    return result


def _integer(value):
    number = _fraction(value)
    _require(number.denominator == 1, "quantity is not integer", action="verify_quantity")
    return number.numerator


def _day(value):
    try:
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError("noncanonical")
        return result
    except (ValueError, TypeError) as error:
        raise Stop("invalid date", action="verify_date") from error


def _one(order, mark, close, first_session):
    """Сначала вычислить исход из заявки и датированных данных без эталона fills"""
    key = {name: order.get(name, "") for name in TRADE}
    _require(all(key.values()) and key["model"] in ("H", "B", "M"), "invalid order key", key=key)
    _require(date(2019, 12, 31) <= _day(key["signal"]) < _day(key["execution"]) <= date(2020, 12, 30)
             and key["execution"] == first_session, "execution is not the first session", key=key, action="verify_calendar")
    held, signed = _integer(order.get("held_at_signal")), _integer(order.get("signed_order"))
    _require(held > 0 and signed < 0 and -signed <= held, "invalid sale quantity", key=key, action="verify_quantity")
    declared_mark = _fraction(order.get("signal_mark_usd"), positive=True)
    declared_limit = _fraction(order.get("order_limit_usd"))
    _require(declared_limit == Fraction(sensitivity.sell_limit_cents(declared_mark), 100),
             "sale limit differs from R26 boundary", key=key, action="verify_limit")
    row = {**key, "symbol": "", "active": "", "held_at_signal": held, "signed_order": signed,
           "mark_status": "UNKNOWN", "price_status": "UNKNOWN", "mark_usd": "", "close_usd": "",
           "limit_cents": "", "last_full_bp": "", "first_not_full_bp": "", "price_at_last_full": "",
           "price_at_first_not_full": "", "order_status": "UNKNOWN", "modeled_fill": "", "modeled_fill_price_usd": "",
           "modeled_commission_usd": "", "modeled_residual_shares": "", "position_effect": "UNKNOWN",
           "reference_check": "NOT_COMPARABLE", "scope": "TEST_ONLY", "authorization": "NOT_GRANTED",
           "reason": "MARK_OR_FIRST_CLOSE_UNKNOWN", "last_accepted_date": "UNKNOWN"}
    if mark is not None:
        _require((mark.get("signal"), mark.get("security_id"), mark.get("next_session"), mark.get("source_next_session")) ==
                 (key["signal"], key["security_id"], key["execution"], key["execution"]), "signal mark key or calendar differs", key=key, action="verify_mark")
        row["symbol"], row["active"] = mark.get("source_symbol", ""), mark.get("active", "")
        _require(row["active"] in ("0", "1"), "invalid active flag", key=key, action="verify_mark")
        if mark.get("nominal_mark_admitted") == "1":
            _require(mark.get("admission") == "CONDITIONAL" and mark.get("mark_status") == "conditional_nominal_close",
                     "inconsistent mark status", key=key, action="verify_mark")
            try:
                stamp = datetime.fromisoformat(mark["signal_at_utc"].replace("Z", "+00:00"))
            except (KeyError, AttributeError, TypeError, ValueError) as error:
                raise Stop("invalid signal timestamp", key=key, action="verify_mark") from error
            _require(stamp.utcoffset() is not None and stamp.astimezone(timezone.utc).isoformat() ==
                     key["signal"] + "T23:00:00+00:00", "mark not known at signal", key=key, action="verify_mark")
            _require(_fraction(mark.get("mark_usd"), positive=True) == declared_mark,
                     "source and order marks differ", key=key, action="verify_mark")
            row.update(mark_status="CONDITIONAL", mark_usd=mark["mark_usd"],
                       limit_cents=sensitivity.sell_limit_cents(declared_mark))
        else:
            _require(mark.get("nominal_mark_admitted") == "0", "invalid mark admission", key=key, action="verify_mark")
    if close is not None:
        _require((close.get("signal"), close.get("date"), close.get("security_id")) ==
                 (key["signal"], key["execution"], key["security_id"]), "first close key differs", key=key, action="verify_price")
        if close.get("admissible") == "OK":
            _require(close.get("source_status") == "conditional_nominal_vendor_close" and close.get("unit") == "USD"
                     and close.get("cash_failure") == "false" and close.get("basis_failure") == "false"
                     and _fraction(close.get("share_factor_from_anchor"), positive=True) == 1,
                     "inconsistent price status", key=key, action="verify_price")
            price = _fraction(close.get("admissible_close_usd"), positive=True)
            _require(price == _fraction(close.get("source_close_usd"), positive=True),
                     "source and admitted close differ", key=key, action="verify_price")
            row.update(price_status="CONDITIONAL", close_usd=close["admissible_close_usd"])
        else:
            _require(close.get("admissible") == "UNKNOWN" and not close.get("admissible_close_usd"),
                     "invalid price status", key=key, action="verify_price")
    if row["mark_status"] != "CONDITIONAL" or row["price_status"] != "CONDITIONAL":
        return row
    bound = sensitivity.boundary(row["close_usd"], row["limit_cents"])
    row.update(bound)
    if _fraction(row["close_usd"], positive=True) < Fraction(row["limit_cents"], 100):
        row.update(order_status="REJECT", modeled_fill=0, modeled_commission_usd="0",
                   modeled_residual_shares=held, position_effect="POSITION_UNCHANGED", reason="OUTSIDE_LIMIT")
        return row
    fee = abs(signed) * _fraction(row["close_usd"], positive=True) * Fraction(3, 10000)
    row.update(order_status="FULL", modeled_fill=signed, modeled_fill_price_usd=str(_fraction(row["close_usd"], positive=True)),
               modeled_commission_usd=str(fee), modeled_residual_shares=held + signed,
               position_effect="FULL_POSITION_EXIT" if held + signed == 0 else "PARTIAL_POSITION_SALE",
               reason="CONDITIONAL_FULL_ORDER")
    return row


def _compute(orders, marks, closes, windows, sessions):
    order_map = _index(orders, TRADE)
    mark_map = _index(marks, ("signal", "security_id"))
    close_map = _index(closes, ("signal", "date", "security_id"))
    window_map = _index(windows, ("signal",))
    session_map = _index(sessions, ("signal", "date"))
    sales = []
    for key, order in sorted(order_map.items()):
        if _integer(order["signed_order"]) >= 0:
            continue
        model, signal, execution, security = key
        _require((signal,) in window_map and (signal, execution) in session_map,
                 "sale absent from calendar", key=dict(zip(TRADE, key)), action="verify_calendar")
        days = sorted(day for s, day in session_map if s == signal)
        _require(days and days[0] == window_map[(signal,)]["execution"], "invalid first calendar session",
                 key=dict(zip(TRADE, key)), action="verify_calendar")
        sales.append(_one(order, mark_map.get((signal, security)), close_map.get((signal, execution, security)), days[0]))
    _require(len(sales) == 14, "expected fourteen saved sales", action="verify_coverage")
    return sales


def _compare(calculated, fills):
    """Эталонные fills используются только после собственной сборки результатов"""
    reference = _index(fills, TRADE)
    for row in calculated:
        key = tuple(row[name] for name in TRADE)
        _require(key in reference, "saved fill key missing", key=dict(zip(TRADE, key)), action="verify_reference")
        source = reference[key]
        if row["order_status"] == "UNKNOWN":
            continue
        _require(_integer(source["archived_fill"]) == row["modeled_fill"],
                 "saved fill quantity differs", key=dict(zip(TRADE, key)), action="verify_reference")
        if row["order_status"] == "FULL":
            _require(_fraction(source["fill_price_usd"], positive=True) == _fraction(row["modeled_fill_price_usd"], positive=True),
                     "saved fill price differs", key=dict(zip(TRADE, key)), action="verify_reference")
        else:
            _require(not source["fill_price_usd"], "rejected order has saved price", key=dict(zip(TRADE, key)), action="verify_reference")
        _require(_fraction(source["commission_usd"]) == _fraction(row["modeled_commission_usd"]),
                 "saved commission differs", key=dict(zip(TRADE, key)), action="verify_reference")
        row["reference_check"] = "PASS"
    return calculated


def build(read):
    """Вычислить 14 продаж и затем отдельно сверить сохраненный эталон"""
    orders = _read(read, ORDERS)
    marks = _read(read, sensitivity.MARKS)
    closes = _read(read, sensitivity.CLOSES)
    windows = _read(read, sensitivity.WINDOWS)
    sessions = _read(read, sensitivity.SESSIONS)
    calculated = _compute(orders, marks, closes, windows, sessions)
    fills = _read(read, FILLS)
    return _compare(calculated, fills)
