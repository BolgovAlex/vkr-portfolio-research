"""Причины ценовых пропусков и точная связь с готовыми реестрами"""

from collections import defaultdict


KEY_FIELDS = ("signal", "date", "security_id")
MARK_FIELDS = ("signal", "security_id")


def key_for(row, fields=KEY_FIELDS):
    return tuple(row[name] for name in fields)


def index_rows(rows, fields, label, wanted=None):
    indexed = {}
    for row in rows:
        key = key_for(row, fields)
        if wanted is not None and key not in wanted:
            continue
        if key in indexed:
            raise ValueError(f"{label}/{'/'.join(key)}: повтор ключа")
        indexed[key] = row
    return indexed


def required_row(index, key, label):
    if key not in index:
        raise ValueError(f"{label}/{'/'.join(key)}: отсутствует строка по точному ключу")
    return index[key]


def price_cause(row):
    count = int(row["source_rows"])
    present = bool(row["source_close_usd"])
    if count == 0:
        if present:
            raise ValueError(f"{'/'.join(key_for(row))}: цена без строки источника")
        return "MISSING_SOURCE_ROW"
    if count != 1:
        return "SOURCE_ROW_COUNT_UNRESOLVED"
    if row["unit"] != "USD":
        return "CURRENCY_UNRESOLVED"
    if row["basis_failure"].lower() == "true":
        return "BASIS_UNRESOLVED"
    if row["cash_failure"].lower() == "true":
        return "CASH_EVENT_UNRESOLVED"
    if not present:
        return "CLOSE_FIELD_UNAVAILABLE"
    return "NOMINAL_CLOSE_UNCONFIRMED"


def event_index(events, wanted):
    scoped = (row for row in events if key_for(row) in wanted)
    unique = index_rows(scoped, (*KEY_FIELDS, "event_type"), "events")
    grouped = defaultdict(list)
    for key, event in unique.items():
        grouped[key[:-1]].append(event)
    return grouped


def verification(row, expected, issue_field, status_field, reason_field, label, key):
    if row[status_field] not in ("UNKNOWN", "STOP") or row[reason_field] != expected[issue_field]:
        raise ValueError(f"{label}/{'/'.join(key)}: причина или статус расходятся с описью пропусков")


def price_row(gap, reach, close, execution_index, mark_index, events):
    key = key_for(gap)
    verification(close, gap, "close_issue", "admissible", "reason", "closes", key)
    if close["admissible_close_usd"]:
        raise ValueError(f"closes/{'/'.join(key)}: недопущенная цена в поле допустимой цены")
    if gap["status"] != reach["status"] or gap["cohort"] != reach["cohort"]:
        raise ValueError(f"reachability/{'/'.join(key)}: разошлись статус или группа")
    if len(events) != int(gap["r25_event_rows"]):
        raise ValueError(f"events/{'/'.join(key)}: не совпало число событий")

    reported_execution = gap["execution_issue"]
    if reported_execution:
        execution = required_row(execution_index, key, "execution")
        verification(execution, gap, "execution_issue", "admissible", "reason", "execution", key)
    else:
        execution = {}

    reported_mark = gap["signal_mark_issue"]
    if reported_mark:
        mark_key = key_for(gap, MARK_FIELDS)
        mark = required_row(mark_index, mark_key, "marks")
        verification(mark, gap, "signal_mark_issue", "admission", "mark_status", "marks", mark_key)
    else:
        mark = {}

    return {
        **dict(zip(KEY_FIELDS, key, strict=True)),
        "symbol": reach["symbol"],
        "cohort": gap["cohort"],
        "applicability": reach["applicability"],
        "gap_status": gap["status"],
        "price_cause": price_cause(close),
        "nominal_close_status": close["admissible"],
        "source_rows": close["source_rows"],
        "source_close_present": "YES" if close["source_close_usd"] else "NO",
        "admissible_close_present": "YES" if close["admissible_close_usd"] else "NO",
        "source_status": close["source_status"],
        "unit": close["unit"],
        "unit_evidence": close["unit_evidence"],
        "share_factor_from_anchor": close["share_factor_from_anchor"],
        "cash_failure": close["cash_failure"],
        "basis_failure": close["basis_failure"],
        "close_issue": close["reason"],
        "r25_event_rows": len(events),
        "r25_event_type": "|".join(sorted(event["event_type"] for event in events)),
        "r25_event_status": "|".join(sorted(event["source_status"] for event in events)),
        "r25_event_usability": "|".join(sorted(event["usability"] for event in events)),
        "execution_status": execution.get("admissible", ""),
        "execution_source_rows": execution.get("source_rows", ""),
        "execution_issue": reported_execution,
        "signal_mark_admission": mark.get("admission", ""),
        "signal_mark_issue": reported_mark,
    }


def locator_fields(reference, label, key):
    locator = reference.get(key)
    if locator is None:
        return {
            f"{label}_match": "NO_EXACT_LOCATOR_IN_REFERENCE",
            f"{label}_status": "",
            f"{label}_admission": "",
            f"{label}_row": "",
            f"{label}_row_sha256": "",
            f"{label}_scheduled_pay_date_candidate": "",
        }
    if (locator["source"], locator["match"], locator["source_status"], locator["admission"]) != (
        label.upper(), "ID_DATE", "LOCATOR_ONLY", "NOT_GRANTED"
    ):
        raise ValueError(f"{label}/{'/'.join(key)}: готовый указатель не имеет ожидаемого статуса")
    if not {"security_id", "symbol"}.issubset(locator["id_fields"]) or "ex_date" not in locator["date_fields"]:
        raise ValueError(f"{label}/{'/'.join(key)}: в указателе не подтвержден точный ключ")
    return {
        f"{label}_match": locator["match"],
        f"{label}_status": locator["source_status"],
        f"{label}_admission": locator["admission"],
        f"{label}_row": locator["row_number"],
        f"{label}_row_sha256": locator["row_sha256"],
        f"{label}_scheduled_pay_date_candidate": locator["candidates"].get("scheduled_pay_date", ""),
    }


def active_row(price, events, d20, d21):
    dividends = [event for event in events if event["event_type"] == "dividends"]
    key = key_for(price)
    if len(dividends) != 1 or dividends[0]["source_symbol"] != price["symbol"]:
        raise ValueError(f"events/{'/'.join(key)}: нет однозначного денежного события того же выпуска")
    event = dividends[0]
    locator_key = price["security_id"], event["source_symbol"], event["date"]
    return {
        **dict(zip(KEY_FIELDS, key, strict=True)),
        "symbol": price["symbol"],
        "applicability": price["applicability"],
        "v1_security_id": event["v1_security_id"],
        "event_type": event["event_type"],
        "event_source_status": event["source_status"],
        "event_usability": event["usability"],
        "cash_per_historical_share_status": "UNKNOWN" if event["usability"] != "CONDITIONAL" else "CONDITIONAL",
        "r25_cash_field_present": "YES" if event["cash_per_share_usd"] else "NO",
        "r25_scheduled_date": event["scheduled_date"],
        "price_cause": price["price_cause"],
        "raw_close_present": price["source_close_present"],
        "price_unit": price["unit"],
        "share_factor_from_anchor": price["share_factor_from_anchor"],
        "cash_failure": price["cash_failure"],
        "basis_failure": price["basis_failure"],
        "nominal_close_status": price["nominal_close_status"],
        **locator_fields(d20, "d20", locator_key),
        **locator_fields(d21, "d21", locator_key),
        "after_amount_is_proved": (
            "Подтвердить разрешение CASH_FAILURE для денежного события и номинальный Close в USD "
            "на историческую акцию по тому же ключу, затем получить допуск"
        ),
    }


def summarize(prices):
    groups = defaultdict(list)
    for row in prices:
        groups[row["price_cause"]].append(row)
    return [
        {
            "price_cause": cause,
            "keys": len(rows),
            "active_keys": sum(row["cohort"] == "ACTIVE" for row in rows),
            "old_keys": sum(row["cohort"] == "OLD" for row in rows),
            "raw_close_fields_present": sum(row["source_close_present"] == "YES" for row in rows),
        }
        for cause, rows in sorted(groups.items())
    ]


def evidence_tables(gaps, reachability, closes, execution, marks, events, d20, d21):
    """Связывает сроки из готовых указателей с пропусками по точному ключу"""
    gap_index = index_rows(gaps, KEY_FIELDS, "gaps")
    wanted = set(gap_index)
    close_index = index_rows(closes, KEY_FIELDS, "closes", wanted)
    reach_index = index_rows(reachability, KEY_FIELDS, "reachability", wanted)
    execution_keys = {key for key, row in gap_index.items() if row["execution_issue"]}
    mark_keys = {key_for(row, MARK_FIELDS) for row in gaps if row["signal_mark_issue"]}
    execution_index = index_rows(execution, KEY_FIELDS, "execution", execution_keys)
    mark_index = index_rows(marks, MARK_FIELDS, "marks", mark_keys)
    event_groups = event_index(events, wanted)

    prices, active = [], []
    locator_columns = ("expected_id", "symbol", "ex")
    d20_index = index_rows(d20["locators"], locator_columns, "D20")
    d21_index = index_rows(d21["locators"], locator_columns, "D21")
    for key, gap in sorted(gap_index.items(), key=lambda item: (item[0][1], item[0][2], item[0][0])):
        reach = required_row(reach_index, key, "reachability")
        close = required_row(close_index, key, "closes")
        matching_events = event_groups[key]
        row = price_row(gap, reach, close, execution_index, mark_index, matching_events)
        prices.append(row)
        if row["cohort"] == "ACTIVE" and reach["requires_source_if_held"] == "YES":
            active.append(active_row(row, matching_events, d20_index, d21_index))

    return {
        "price_evidence.csv": prices,
        "active_price_evidence.csv": active,
        "price_evidence_summary.csv": summarize(prices),
    }
