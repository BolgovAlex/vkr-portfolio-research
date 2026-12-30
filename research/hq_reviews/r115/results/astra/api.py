"""Совместные условные требования по всем ветвям одного события R115"""

from fractions import Fraction
import re


SEARS = "TERMS|CUSIP.812387108|2005-03-24|CONVERSION"
UNOCAL = "TERMS|CUSIP.915289102|2005-08-10|CONVERSION"
CASH = "valid_cash_election"
STOCK = "valid_stock_election"
MIXED = "default_or_mixed"
NO_CHOICE = "no_valid_election"

# Закрытая схема идентичности и состава ветвей из shared/terms.csv на ревизии R115
# Числа читаются только из переданных строк, состав не выводится из их подмножества
ORDINARY = frozenset((
    "GAP|TWX-200101|2001-01-11|CONVERSION",
    "GAP|AGC-200108|2001-08-29|CONVERSION",
    "GAP|RAL-200112|2001-12-12|CONVERSION",
    "GAP|IMNX-200207|2002-07-15|CONVERSION",
    "GAP|COC-B-200208|2002-08-30|CONVERSION",
    "GAP|RATL-200302|2003-02-21|CONVERSION",
    "GAP|MIR-201012|2003-07-15|VENUE",
    "GAP|CMX-200703|2007-03-22|CONVERSION",
    "GAP|HET-200801|2008-01-28|CONVERSION",
    "GAP|WAMUQ-201203|2008-09-29|VENUE",
    "GAP|MTLQQ-201103|2009-06-02|VENUE",
    "GAP|SGP-200911|2009-11-03|CONVERSION",
    "GAP|CBE-201211|2012-11-30|CONVERSION",
    "TERMS|CUSIP.390568103|2005-07-01|CONVERSION",
    "TERMS|CUSIP.892335100|2005-07-21|CONVERSION",
    "TERMS|CUSIP.867363103|2005-08-11|CONVERSION",
    "TERMS|CUSIP.74406A102|2005-10-01|CONVERSION",
    "TERMS|CUSIP.373298108|2005-12-23|CONVERSION",
    "TERMS|CUSIP.55262L100|2006-01-01|CONVERSION",
    "TERMS|CUSIP.758110100|2006-01-31|CONVERSION",
))


def required(event):
    if event == SEARS:
        return (NO_CHOICE, CASH, STOCK)
    if event == UNOCAL:
        return (MIXED, CASH, STOCK)
    if event in ORDINARY:
        return ("ordinary",)
    raise ValueError("unregistered event")


def amount(text, quantity):
    if text != "" and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError("invalid coefficient")
    coefficient = None if text == "" else Fraction(text)
    if quantity == 0 or coefficient == 0:
        return Fraction(0)
    if quantity is None or coefficient is None:
        return None
    return quantity * coefficient


def alternatives(rows, quantity):
    """Вернуть все совместные пары целиком, без special и без округления дроби"""
    if quantity is not None and (type(quantity) is not int or quantity < 0):
        raise ValueError("invalid quantity")
    if isinstance(rows, (str, bytes, dict)):
        raise ValueError("one event required")
    try:
        source = iter(rows)
    except TypeError as error:
        raise ValueError("rows required") from error

    event = None
    pairs = {}
    successor = None
    fields = ("series", "issue", "effective", "kind", "event_id", "branch", "cash", "ratio", "successor")
    for row in source:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) for k in fields):
            raise ValueError("invalid terms row")
        key = "|".join(row[k] for k in fields[:4])
        if key != row["event_id"] or event not in (None, key):
            raise ValueError("mixed or inconsistent event")
        event = key
        if row["kind"] == "VENUE" and (row["cash"] or row["ratio"] or row["successor"]):
            raise ValueError("venue event without conversion terms required")
        branch = row["branch"]
        if branch in pairs:
            raise ValueError("duplicate or conflicting branch")
        if row["successor"]:
            if successor not in (None, row["successor"]):
                raise ValueError("incompatible share units")
            successor = row["successor"]
        pairs[branch] = (amount(row["cash"], quantity), amount(row["ratio"], quantity))

    order = required(event)
    if pairs.keys() != set(order):
        raise ValueError("missing or unexpected branch")
    complete = all(None not in pair for pair in pairs.values())
    return {"pairs": {k: pairs[k] for k in order}, "complete": complete,
            "unique": complete and len(set(pairs.values())) == 1}
