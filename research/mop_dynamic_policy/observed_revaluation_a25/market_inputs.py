"""Датированные отметки и события из закрепленных слоев S04"""

import csv
import io
from datetime import date, datetime
from decimal import Decimal

import pyarrow as pa
import pyarrow.parquet as pq


NOMINAL = "nominal_close_candidate_usd"
SIGNAL_CLOSE = "close_nominal_candidate_usd"
MARK_FIELDS = ("signal_date", "date", "security_id", NOMINAL, "basis_failure", "cash_failure")
EVENT_FIELDS = ("signal_date", "date", "security_id", "source_symbol", "event_type",
                "event_status", "cash_usd", "split_ratio", "payable_on",
                "basis_failure", "cash_failure")


def _day(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    return date.fromisoformat(str(value)).isoformat() if value else ""


def _decimal(value):
    if value is None or value == "":
        return None
    result = Decimal(str(value))
    return result if result.is_finite() else None


def _true(value):
    return value is True or value == "True"


def _clear(row, field):
    return row[field] is False or row[field] == "False"


def _indexed(rows, fields):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        if key in result:
            raise ValueError(f"Дублированный ключ S04 {key}")
        result[key] = row
    return result


def _parquet(data, keys, fields, date_field, past_anchor=False):
    dates = sorted((day, sids) for day, sids in keys.items() if sids)
    for start in range(0, len(dates), 24):
        filters = []
        for day, sids in dates[start:start + 24]:
            stamp = datetime.fromisoformat(day)
            clause = [(date_field, "=", stamp), ("security_id", "in", sorted(sids))]
            if past_anchor:
                clause.append(("signal_date", "<", stamp))
            filters.append(clause)
        table = pq.read_table(pa.BufferReader(pa.py_buffer(data)), columns=list(fields),
                              filters=filters, use_threads=False)
        for row in table.to_pylist():
            row[date_field] = _day(row[date_field])
            row["signal_date"] = _day(row["signal_date"])
            day, sid = row[date_field], row["security_id"]
            anchor = row["signal_date"]
            if sid not in keys.get(day, ()) or (past_anchor and (not anchor or anchor >= day)):
                raise ValueError(f"Ключ за пределами проекции S04 {(day, sid)}")
            yield row


def _csv(data, keys):
    return _indexed(
        (row for row in csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""))
         if row["security_id"] in keys.get(row["date"], ())),
        ("date", "security_id"),
    )


def _key_sets(pairs):
    result = {}
    for day, sid in pairs:
        result.setdefault(day, set()).add(sid)
    return result


def _latest(rows):
    grouped = _indexed(rows, ("date", "security_id", "signal_date"))
    result = {}
    for (day, sid, _), row in sorted(grouped.items()):
        result[day, sid] = row
    return result


def _mark(source, anchor="", price=None, reason=""):
    return dict(price=price, source=source, anchor=anchor, reason=reason)


def _signal_rows(raw, keys):
    fields = ("signal_date", "security_id", "source_symbol", "nominal_mark_admitted", SIGNAL_CLOSE,
              "signal_at_utc", "latest_anchor_session", "latest_anchor_published_at_utc")
    return _indexed(_parquet(raw["signal_marks"], keys, fields, "signal_date"),
                    ("signal_date", "security_id"))


def _signal_mark(row):
    source = "signal_marks"
    if row is None:
        return _mark(source, reason="missing_signal_mark")
    anchor = _day(row["latest_anchor_session"])
    price = _decimal(row[SIGNAL_CLOSE])
    if not _true(row["nominal_mark_admitted"]) or price is None or price <= 0:
        return _mark(source, anchor, reason="signal_mark_not_admitted")
    published = row["latest_anchor_published_at_utc"]
    signal_at = row["signal_at_utc"]
    if not anchor or published is None or signal_at is None:
        return _mark(source, anchor, reason="missing_signal_anchor_timestamp")
    if (anchor > row["signal_date"] or published.utcoffset() is None or signal_at.utcoffset() is None
            or published > signal_at):
        return _mark(source, anchor, reason="signal_anchor_unavailable_at_decision")
    return _mark(source, anchor, price)


def _daily_mark(row, source, gap, xel, anchor_signal):
    if row is None:
        return _mark("daily_marks", reason="missing_dated_close")
    anchor = row["signal_date"]
    price = _decimal(row[NOMINAL])
    if not _clear(row, "basis_failure"):
        return _mark(source, anchor, reason="unconfirmed_nominal_basis")
    if source == "continuation_marks" and not _true(row["identity_for_exit"]):
        return _mark(source, anchor, reason="unconfirmed_continuation_identity")
    if not _clear(row, "cash_failure") or price is not None:
        gap = xel = None
    if gap and _decimal(gap["cta_consolidated_close_usd"]) is not None:
        if (gap["price_status"] != "fresh_daily_close_candidate" or gap["signal_date"] != anchor
                or source != "daily_marks" or xel):
            return _mark("gaps", anchor, reason="gap_overlay_not_bound_to_dated_basis")
        price = _decimal(gap["cta_consolidated_close_usd"])
        source = "gaps"
    if xel:
        volume = _decimal(xel["volume"])
        if (not _true(xel["fresh"]) or volume is None or volume <= 0 or not anchor_signal
                or not _true(anchor_signal["nominal_mark_admitted"])
                or anchor_signal["source_symbol"] != xel["symbol"]):
            return _mark("xel_marks", anchor, reason="unconfirmed_xel_overlay")
        price = _decimal(xel["nominal_close_usd"])
        source = "xel_marks"
    if price is None or price <= 0:
        return _mark(source, anchor, reason="missing_positive_dated_close")
    return _mark(source, anchor, price)


def _unknown_event(source, anchor, reason):
    return dict(kind="UNKNOWN", amount=None, ratio=None, pay="", source=source,
                reason=reason, anchor=anchor)


def _event(row, source, day, cash_terms):
    anchor = row["signal_date"]
    kind, ratio = row["event_type"], _decimal(row["split_ratio"])
    amount, pay = _decimal(row["cash_usd"]), _day(row["payable_on"])
    if not _clear(row, "basis_failure"):
        return _unknown_event(source, anchor, "unconfirmed_event_basis")
    if kind == "dividends" and ratio == 1:
        if not _clear(row, "cash_failure"):
            for label, term in cash_terms:
                if (term and row["event_status"] == "unresolved_cash_amount_or_payment"
                        and row["source_symbol"] == term["symbol"]):
                    amount, pay = _decimal(term["amount_usd"]), _day(term["pay_date"])
                    if amount is not None and amount > 0 and pay >= day:
                        source = f"{source}+{label}"
                        break
            else:
                return _unknown_event(source, anchor, "unconfirmed_cash_terms")
        if amount is None or amount < 0 or (amount > 0 and pay < day):
            return _unknown_event(source, anchor, "unconfirmed_cash_amount_or_pay_date")
    elif (kind == "splits" and ratio is not None and ratio > 0 and ratio != 1
          and amount in (None, Decimal(0)) and _clear(row, "cash_failure")):
        amount = Decimal(0)
    else:
        return _unknown_event(source, anchor, "unsupported_quantity_event")
    return dict(kind=kind, amount=amount, ratio=ratio, pay=pay, source=source,
                reason="", anchor=anchor)


def _dated_events(raw, held_by_day, base_paths, continuation, original, corrections, carried):
    cash_r2 = _csv(raw["cash_r2"], held_by_day)
    cash_r3 = _csv(raw["cash_r3"], held_by_day)
    event_keys = {(key[0], key[1]) for key in (*original, *corrections)} | set(carried)
    result = {}
    for key in sorted(event_keys):
        day, sid = key
        path = base_paths.get(key) or continuation.get(key)
        if path is None:
            result[key] = _unknown_event("events", "", "missing_event_path")
            continue
        anchor = path["signal_date"]
        if key in base_paths:
            row, source = original.get((day, sid, anchor)), "events"
            replacement = corrections.get((day, sid, anchor))
            if replacement is not None:
                if not row or not _true(row["cash_failure"]) or not _clear(replacement, "cash_failure"):
                    result[key] = _unknown_event("corrections", anchor, "unconfirmed_correction_base")
                    continue
                row, source = replacement, "corrections"
        else:
            row, source = carried.get(key), "continuation_events"
            if row is None or row["signal_date"] != anchor or not _true(path["identity_for_exit"]):
                result[key] = _unknown_event(source, anchor, "unconfirmed_continuation_event")
                continue
        if row is not None:
            terms = (("cash_r2", cash_r2.get(key)), ("cash_r3", cash_r3.get(key)))
            result[key] = _event(row, source, day, terms)
    return result


def load_market(raw, signal_keys, daily_keys, held_by_day):
    """Вернуть отметки и события по ключам (дата, CUSIP)"""
    for keys in (signal_keys, daily_keys, held_by_day):
        if any(day != _day(day) or not "2019-12-31" <= day <= "2020-12-01" for day in keys):
            raise ValueError("Дата за пределами A25")

    original = _indexed(_parquet(raw["events"], held_by_day, EVENT_FIELDS, "date", past_anchor=True),
                        ("date", "security_id", "signal_date"))
    corrections = _indexed(
        _parquet(raw["corrections"], held_by_day, EVENT_FIELDS, "date", past_anchor=True),
        ("date", "security_id", "signal_date"),
    )
    carried = _csv(raw["continuation_events"], held_by_day)
    event_pairs = {(key[0], key[1]) for key in (*original, *corrections)} | set(carried)
    pairs = {(day, sid) for day, sids in daily_keys.items() for sid in sids}

    daily = _latest(_parquet(raw["daily_marks"], daily_keys, MARK_FIELDS, "date", past_anchor=True))
    # Для событий вне целевых закрытий достаточно ключа якоря
    event_anchors = _latest(_parquet(
        raw["daily_marks"], _key_sets(event_pairs - pairs), ("date", "security_id", "signal_date"),
        "date", past_anchor=True,
    ))
    base_paths = {**daily, **event_anchors}
    continuation = _csv(raw["continuation_marks"], _key_sets(event_pairs | pairs))
    if base_paths.keys() & continuation.keys():
        raise ValueError("Продолжение S04 пересекается с исходной дневной лентой")
    if any(not row["signal_date"] or row["signal_date"] >= key[0]
           for key, row in continuation.items()):
        raise ValueError("У продолжения S04 нет прошлого якоря")

    gaps = _csv(raw["gaps"], daily_keys)
    xel = _csv(raw["xel_marks"], daily_keys)
    signal = _signal_rows(raw, signal_keys)
    xel_anchor_pairs = {(base_paths[key]["signal_date"], key[1])
                        for key in xel if key in base_paths} - signal.keys()
    xel_anchors = _signal_rows(raw, _key_sets(xel_anchor_pairs))
    signal_marks = {(day, sid): _signal_mark(signal.get((day, sid)))
                    for day, sids in sorted(signal_keys.items()) for sid in sorted(sids)}
    daily_marks = {}
    for key in sorted(pairs):
        row, source = daily.get(key), "daily_marks"
        if row is None and key in continuation:
            row, source = continuation[key], "continuation_marks"
        anchor_signal = None
        if key in xel and row is not None:
            anchor_key = (row["signal_date"], key[1])
            anchor_signal = signal.get(anchor_key) or xel_anchors.get(anchor_key)
        daily_marks[key] = _daily_mark(row, source, gaps.get(key), xel.get(key), anchor_signal)
    events = _dated_events(raw, held_by_day, base_paths, continuation, original, corrections, carried)
    return signal_marks, daily_marks, events
