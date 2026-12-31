"""Условный перенос единиц S04 через общую сессию двух якорей"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction


END = "2021-12-31"
QUOTE = "conditional_nominal_vendor_close"
DOCUMENTED_SPLIT = "quantity_split_with_document"
SOURCES = ("base", "correction", "overlay", "split", "distribution")
ENTRY_EVENTS = {
    "no_recorded_event", "cash_amount_and_payable_supported", "unresolved_cash_amount_or_payment",
    "payment_outside_development", "primary_cash_and_cta_supported_price_basis", DOCUMENTED_SPLIT,
}


def _day(value):
    try:
        if date.fromisoformat(value).isoformat() == value and value <= END:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("Нужна точная дата ISO в пределах 2021 года")


def _month(day):
    return int(day[:4]) * 12 + int(day[5:7])


def _number(value, *, text=False):
    if type(value) not in (int, float, Decimal, Fraction) and not (text and isinstance(value, str)):
        return None
    try:
        number = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return number if number > 0 else None


def _quote(row):
    if row is None or row.get("quote") != QUOTE or row.get("basis_failure") is True:
        return None
    return _number(row.get("price"))


def _nominal(old, new, security_id, day, rows):
    indexed = {old: {}, new: {}}
    for row in rows:
        if not isinstance(row, dict) or not {"kind", "date", "anchor", "security_id", "quote", "price"} <= row.keys():
            raise ValueError("Неполная строка номинала")
        current, anchor, kind = _day(row["date"]), row["anchor"], row["kind"]
        if (
            row["security_id"] != security_id or anchor not in indexed or not anchor < current <= day
            or kind not in ("entry", "path")
        ):
            raise ValueError(f"Чужой выпуск, якорь, вид или дата номинала {current}")
        if anchor == new and current != day:
            raise ValueError(f"Новый путь начинается на общей сессии {day}")
        key = current, kind
        if key in indexed[anchor]:
            raise ValueError(f"Повтор строки номинала {anchor} {current} {kind}")
        indexed[anchor][key] = row
    return indexed


def _unit_events(actions, old, new, security_id, day):
    """Индексировать свидетельства о количестве и о владельце символа на дату"""
    per_anchor = {old: defaultdict(list), new: defaultdict(list)}
    symbol_owners = defaultdict(set)
    terms = defaultdict(list)
    distributions = set()
    seen = set()
    for row in actions:
        if not isinstance(row, dict) or "day" not in row or row.get("source") not in SOURCES:
            raise ValueError("Неполная строка события")
        current, source = _day(row["day"]), row["source"]
        if not old < current <= day:
            raise ValueError(f"Событие вне префикса {current}")
        issue = row.get("security_id")
        if source in ("base", "correction"):
            symbol, kind = row.get("source_symbol"), row.get("event_type")
            if symbol and issue:
                symbol_owners[current, symbol].add(issue)
            anchor = row.get("signal_date")
            if issue != security_id or anchor not in per_anchor:
                continue
            if row.get("date") != current:
                raise ValueError(f"Неверная дата события S04 {current}")
            key = source, anchor, current, kind, symbol
            if key in seen:
                raise ValueError(f"Повтор записи события {anchor} {current}")
            seen.add(key)
            per_anchor[anchor][current].append(row)
        elif source == "split":
            if row.get("event_date") != current:
                raise ValueError(f"Неверная дата условия дробления {current}")
            terms[current, row.get("source_symbol"), row.get("event_type")].append(row)
        elif source == "distribution" and issue == security_id:
            distributions.add(current)
    return per_anchor, symbol_owners, terms, distributions


def _split_on(rows, current, security_id, symbol_owners, terms, distributions):
    """Принять единственное количество, подтвержденное для точного выпуска"""
    if current in distributions or any(row.get("basis_failure") is not False for row in rows):
        return None, "EVENT_BASIS_UNKNOWN"
    possibilities = set()
    for row in rows:
        if row.get("event_type") == "dividends":
            continue
        if row.get("event_type") != "splits" or row.get("event_status") != DOCUMENTED_SPLIT:
            return None, "UNRESOLVED_QUANTITY_EVENT"
        symbol = row.get("source_symbol")
        if not symbol or symbol_owners[current, symbol] != {security_id}:
            return None, "AMBIGUOUS_EVENT_SYMBOL"
        factor = _number(row.get("split_ratio"), text=True)
        if factor is None:
            return None, "SPLIT_RATIO_UNKNOWN"
        evidence = terms.get((current, symbol, "splits"), ())
        if any(_number(item.get("amount_or_ratio"), text=True) != factor for item in evidence):
            return None, "SPLIT_TERMS_CONFLICT"
        possibilities.add((symbol, factor))
    if len(possibilities) > 1:
        return None, "SPLIT_TERMS_CONFLICT"
    return next(iter(possibilities), (None, Fraction(1))), "OK"


def _path(anchor, indexed, day, security_id, evidence, days):
    result = {
        "price": None, "entry_price": None, "factor": None, "holder_factor": None,
        "quantity_reason": "NO_PATH", "price_reason": "NO_PATH", "complete_prices": False, "shared_split": None,
        "documented_split": False,
    }
    if not indexed:
        return result

    entries = [current for current, kind in indexed if kind == "entry"]
    if len(entries) > 1 or (entries and entries[0] != days[0]):
        raise ValueError(f"Назначение вне первой сессии {anchor}")
    entry = indexed.get((days[0], "entry"))
    first_path = indexed.get((days[0], "path"))
    price = _quote(indexed.get((day, "path")))
    entry_price = _quote(entry)
    first_ok = entry_price is not None and entry_price == _quote(first_path)
    if entry is None:
        result["price_reason"] = "NO_ASSIGNMENT"
    elif indexed.get((day, "path")) is None:
        result["price_reason"] = "MISSING_PATH"
    elif price is None or (day == days[0] and entry_price is None):
        result["price_reason"] = "PRICE_UNKNOWN"
    elif day == days[0] and not first_ok:
        result["price_reason"] = "ENTRY_PATH_CONFLICT"
    else:
        result.update(price=price, price_reason="OK")
    result["entry_price"] = entry_price
    result["complete_prices"] = first_ok and all(_quote(indexed.get((d, "path"))) is not None for d in days)
    if entry is None:
        result["quantity_reason"] = "NO_ASSIGNMENT"
        return result
    if entry.get("event") not in ENTRY_EVENTS:
        result["quantity_reason"] = "ENTRY_BASIS_UNKNOWN"
        return result

    per_anchor, symbol_owners, terms, distributions = evidence
    on_path = set(days)
    if any(anchor < event <= day and event not in on_path for event in distributions) or any(
        current not in on_path and any(row["event_type"] != "dividends" or row["basis_failure"] is not False for row in events)
        for current, events in per_anchor[anchor].items()
    ):
        result["quantity_reason"] = "EVENT_OUTSIDE_SESSION_GRID"
        return result
    previous, first_factor = Fraction(1), None
    for current in days:
        mark = indexed.get((current, "path"))
        if mark is None:
            result["quantity_reason"] = "MISSING_PATH"
            return result
        observed_factor = _number(mark.get("factor"))
        if observed_factor is None or mark.get("basis_failure") is not False:
            result["quantity_reason"] = "PATH_BASIS_UNKNOWN"
            return result
        split, reason = _split_on(
            per_anchor[anchor].get(current, ()), current, security_id, symbol_owners, terms, distributions,
        )
        if reason != "OK":
            result["quantity_reason"] = reason
            return result
        assert split is not None
        _, step = split
        if observed_factor != previous * step or (
            current == days[0] and entry["event"] == DOCUMENTED_SPLIT and step == 1
        ):
            result["quantity_reason"] = "UNCONFIRMED_FACTOR_CHANGE"
            return result
        if step != 1:
            result["documented_split"] = True
            if current == day:
                result["shared_split"] = split
        if first_factor is None:
            first_factor = observed_factor
        previous = observed_factor
    assert first_factor is not None
    result.update(factor=previous, holder_factor=previous / first_factor, quantity_reason="OK")
    return result


def _carry(old, new, security_id, day, rows, actions, *, old_days=None):
    old, new, day = _day(old), _day(new), _day(day)
    censored = new == day == END
    if _month(new) != _month(old) + 1 or (not censored and (day <= new or _month(day) != _month(new) + 1)):
        raise ValueError("Нужны соседние закрытия и общая сессия или правое цензурирование")
    if not isinstance(security_id, str) or not security_id:
        raise ValueError("Нужен точный ключ выпуска")
    nominal = _nominal(old, new, security_id, day, rows)
    evidence = _unit_events(actions, old, new, security_id, day)
    days = sorted({d for d, _ in nominal[old]} | {day}) if old_days is None else old_days
    if (
        not days or days[-1] != day or days != sorted(set(days)) or days[0] <= old
        or any(current not in days for current, _ in nominal[old])
    ):
        raise ValueError("Некорректный календарь старого пути")
    old_side = _path(old, nominal[old], day, security_id, evidence, days)
    new_side = _path(new, nominal[new], day, security_id, evidence, [day])
    old_price, new_local = old_side["price"], new_side["price"]
    old_factor, new_factor = old_side["factor"], new_side["factor"]
    same_shared_event = old_side["shared_split"] == new_side["shared_split"]
    ratio = None if old_factor is None or new_factor is None or not same_shared_event else old_factor / new_factor
    comparable = None if ratio is None or new_local is None else new_local * ratio
    value_ok = None if old_price is None or comparable is None else old_price == comparable
    if censored:
        reason = "RIGHT_CENSORED"
    elif old_side["quantity_reason"] != "OK":
        reason = old_side["quantity_reason"]
    elif new_side["quantity_reason"] != "OK":
        reason = new_side["quantity_reason"]
    elif not same_shared_event:
        reason = "SHARED_SPLIT_NOT_CONFIRMED"
    elif value_ok is None:
        reason = old_side["price_reason"] if old_price is None else new_side["price_reason"]
    else:
        reason = "OK" if value_ok else "PRICE_CONFLICT"
    return {
        "quantity_ok": True if ratio is not None else None,
        "value_ok": value_ok,
        "old_price": old_price,
        "new_price": comparable if comparable is not None else new_local if old_price is None else None,
        "reason": reason,
        "old_price_basis": "OLD_ANCHOR" if old_price is not None else None,
        "new_price_basis": "OLD_ANCHOR" if comparable is not None else (
            "NEW_ANCHOR" if old_price is None and new_local is not None else None
        ),
        "new_local_price": new_local,
        "new_entry_local_price": new_side["entry_price"],
        "new_units_per_old_anchor_unit": ratio,
        "old_holder_multiplier": old_side["holder_factor"],
        "old_price_reason": old_side["price_reason"],
        "new_price_reason": new_side["price_reason"],
        "old_quantity_reason": old_side["quantity_reason"],
        "new_quantity_reason": new_side["quantity_reason"],
        "old_full_price_path": old_side["complete_prices"],
        "documented_split": old_side["documented_split"] or new_side["documented_split"],
        "delivery": "UNKNOWN",
    }


def carry(old, new, security_id, day, rows, actions):
    """Сохранить старую оценку и сравнить новую только в доказанной общей единице"""
    return _carry(old, new, security_id, day, rows, actions)
