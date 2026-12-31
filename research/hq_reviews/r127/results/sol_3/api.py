"""Датированная диагностика единицы акции, котировки и прав S04"""

from datetime import date
from math import isfinite


UNKNOWN = "UNKNOWN"
QUOTE = "conditional_nominal_vendor_close"
CASH_EVENT = "unresolved_cash_amount_or_payment"
BASIS_EVENT = "unresolved_basis_distribution_or_multiple_actions"
SPLIT_EVENT = "quantity_split_with_document"
END = "2021-12-31"


def _date(value, label):
    try:
        if date.fromisoformat(value).isoformat() == value and value <= END:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{label}: INVALID_ISO_DATE")


def _positive(value):
    return (type(value) is int and value > 0) or (type(value) is float and isfinite(value) and value > 0)


def _path_flag(row, name):
    if row is None:
        return None
    value = row.get(name)
    if value is not None and type(value) is not bool:
        raise ValueError(f"path {row['date']}/{name}: EXPECTED_BOOL_OR_NONE")
    return value


def _index(anchor, security_id, days, rows):
    expected = set(days)
    own, other, seen = {}, set(), set()
    for row in rows:
        if not isinstance(row, dict) or row.get("security_id") != security_id:
            raise ValueError("nominal: INVALID_SECURITY_ROW")
        d = _date(row.get("date"), "nominal/date")
        reference = _date(row.get("anchor"), f"nominal {d}/anchor")
        kind = row.get("kind")
        if d not in expected or reference >= d or kind not in ("entry", "path"):
            raise ValueError(f"nominal {d}: INVALID_FRAME_OR_KIND")
        key = (reference, d, kind)
        if key in seen:
            raise ValueError(f"nominal {d}/{kind}: DUPLICATE_OBSERVATION")
        seen.add(key)
        if reference == anchor:
            if not {"price", "quote"} <= row.keys():
                raise ValueError(f"nominal {d}/{kind}: MISSING_PRICE_FIELDS")
            if kind == "entry" and d != days[0]:
                raise ValueError(f"nominal {d}: ENTRY_NOT_FIRST_SESSION")
            own[d, kind] = row
        else:
            other.add(d)
    return own, other


def _quoted(row):
    if row["quote"] != QUOTE:
        if row["quote"] == "unresolved_price_basis":
            return None, "UNRESOLVED_QUOTE_BASIS"
        if row["quote"] == "invalid_or_missing_archive_bar":
            return None, "INVALID_OR_MISSING_BAR"
        return None, "NO_CONDITIONAL_QUOTE"
    value = row["price"]
    if not _positive(value):
        return None, "INVALID_OR_MISSING_BAR"
    return value, "OK"


def _price(path, entry, first, foreign):
    if not path:
        return None, "OTHER_ANCHOR_ONLY" if foreign and entry is None else "MISSING_PATH"
    price, reason = _quoted(path)
    if first and entry is None:
        return None, "MISSING_ENTRY"
    if reason != "OK" or not first:
        return price, reason
    nomination, entry_status = _quoted(entry)
    if entry_status != "OK":
        return None, entry_status
    if nomination != price:
        return None, "ENTRY_PATH_PRICE_CONFLICT"
    return price, "OK"


def units(anchor, security_id, days, rows):
    """Единицы из точного пути, накопленные кассовые препятствия и отдельная цена"""
    _date(anchor, "anchor")
    if not isinstance(security_id, str) or not security_id:
        raise ValueError("security_id: INVALID_KEY")
    if not isinstance(days, (list, tuple)) or not isinstance(rows, list):
        raise ValueError("units: EXPECTED_DAYS_AND_ROWS")
    ordered = [_date(d, "days") for d in days]
    if ordered != sorted(set(ordered)) or (ordered and ordered[0] <= anchor):
        raise ValueError("days: EXPECTED_INCREASING_SESSIONS_AFTER_ANCHOR")

    own, other = _index(anchor, security_id, ordered, rows)
    state_basis = None
    cash_issue, first_cash_reason = False, None
    first_unknown_cash = None
    previous_factor = 1
    result = {}
    for i, d in enumerate(ordered):
        first = i == 0
        path, entry = own.get((d, "path")), own.get((d, "entry"))
        event = entry.get("event") if entry is not None else None
        b = _path_flag(path, "basis_failure")
        c = _path_flag(path, "cash_failure")

        if state_basis is None and (event == BASIS_EVENT or b is True):
            state_basis = "ENTRY_BASIS_EVENT" if event == BASIS_EVENT else "PATH_BASIS_FAILURE"
        if state_basis is not None:
            basis, basis_reason = UNKNOWN, state_basis
        elif b is not False or (first and entry is None):
            basis, basis_reason = UNKNOWN, "BASIS_EVIDENCE_MISSING"
        else:
            basis, basis_reason = "OK", "OK"

        raw_factor = path.get("factor") if path is not None else None
        if not _positive(raw_factor):
            factor, factor_status = None, "MISSING_OR_INVALID_FACTOR"
        elif basis != "OK":
            factor, factor_status = None, "BASIS_UNRESOLVED"
        else:
            factor, factor_status = raw_factor, "OK"
        unit_change = None
        if previous_factor is not None and factor is not None and previous_factor != factor:
            if first:
                unit_change = ("DOCUMENTED_SPLIT_AT_ENTRY" if event == SPLIT_EVENT
                               else "ENTRY_FACTOR_CHANGE_WITHOUT_EVENT")
            else:
                unit_change = "ARCHIVE_FACTOR_CHANGE"
        previous_factor = factor

        if cash_issue is not True:
            if event == CASH_EVENT or c is True:
                cash_issue = True
                first_cash_reason = "ENTRY_CASH_EVENT" if event == CASH_EVENT else "PATH_CASH_FAILURE"
            elif c is None or (first and entry is None):
                cash_issue = None
                if first_unknown_cash is None:
                    first_unknown_cash = "CASH_EVIDENCE_MISSING"
        cash_reason = first_cash_reason or first_unknown_cash or "OK"

        price, price_reason = _price(path, entry, first, d in other)
        valuation = price if basis == "OK" and factor is not None else None
        reason = next(
            (code for code in (price_reason, basis_reason, factor_status, cash_reason) if code != "OK"),
            "OK",
        )
        result[d] = dict(
            factor=factor, basis=basis, cash_issue=cash_issue, spendable=UNKNOWN, reason=reason,
            factor_status=factor_status, basis_reason=basis_reason, price=price,
            price_reason=price_reason, valuation=valuation, event=event,
            unit_change=unit_change, basis_flag=b, cash_flag=c, cash_reason=cash_reason,
            trading=UNKNOWN, historical_access=UNKNOWN,
        )
    return result
