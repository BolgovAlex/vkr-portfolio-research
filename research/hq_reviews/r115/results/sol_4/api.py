"""Датированные границы GAP и доказательность отметки конкретного дня."""

from datetime import date

UNKNOWN = "UNKNOWN"
PRE_HALT = "observed_pre_halt_trade"
UNVERIFIED_OTC = "first_otc_close_unverified"
SECONDARY_CLOSE = "otc_close_secondary_confirmed"
OTC_QUOTE = "otc_end_of_day_quote_corroborated"
OTC_KINDS = {PRE_HALT, UNVERIFIED_OTC, SECONDARY_CLOSE, OTC_QUOTE}
FUND_MARK = "fund_valuation"
ARCHIVE_MARK = "archive_positive_prc"
TRADE_DATE = "confirmed_trade_date"
MARK_ORDER = (PRE_HALT, SECONDARY_CLOSE, OTC_QUOTE, FUND_MARK, ARCHIVE_MARK)


def _day(raw, field):
    if not isinstance(raw, str):
        raise ValueError(f"{field}: ожидается дата YYYY-MM-DD")
    try:
        value = date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field}: ожидается дата YYYY-MM-DD") from exc
    if value.isoformat() != raw:
        raise ValueError(f"{field}: ожидается дата YYYY-MM-DD")
    return value


def _optional_day(record, field):
    if record is None or record.get(field) == "":
        return None
    return _day(record.get(field), field)


def _linked(records, event_id, table):
    if not isinstance(records, list):
        raise ValueError(f"{table}: ожидается список строк")
    for record in records:
        if not isinstance(record, dict) or record.get("event_id") != event_id:
            raise ValueError(f"{table}: строка принадлежит другому событию")
    return records


def _single(records, event_id, table):
    scoped = _linked(records, event_id, table)
    if len(scoped) > 1:
        raise ValueError(f"{table}: повтор события")
    return scoped[0] if scoped else None


def _agree(first, second, field):
    if first is not None and second is not None and first != second:
        raise ValueError(f"{field}: противоречивые даты")
    return first or second


def _arrived(day, as_of):
    return day is not None and day <= as_of


def _visible(day, as_of):
    if day is not None and day <= as_of:
        return day.isoformat()
    return None


def _otc_marks(records, event_id, as_of):
    past = set()
    for row in _linked(records, event_id, "otc"):
        observed = _day(row.get("date"), "otc.date")
        if observed > as_of:
            continue
        kind = row.get("mark_type")
        if not isinstance(kind, str) or kind not in OTC_KINDS:
            raise ValueError("otc: неизвестный тип отметки")
        past.add((observed, kind))
    return past


def _fund_mark(records, event_id, as_of):
    found = False
    for row in _linked(records, event_id, "funds"):
        observed = _day(row.get("as_of_date"), "funds.as_of_date")
        if observed != as_of:
            continue
        prior = _day(row.get("prior_as_of_date"), "funds.prior_as_of_date")
        if prior >= observed:
            raise ValueError("funds: предыдущая дата должна предшествовать оценке")
        # Предыдущее значение из пары известно только из строки с датой observed
        found = True
    return found


def timeline(row, dates, cutoffs, otc, funds, as_of):
    """Вернуть границы GAP и сведения о дне в ретроспективе на дату as_of."""
    if not isinstance(row, dict) or row.get("series") != "GAP":
        raise ValueError("timeline: ожидается строка серии GAP")
    event_id = row.get("event_id")
    kind = row.get("kind")
    if not isinstance(event_id, str) or not event_id or kind not in ("CONVERSION", "VENUE"):
        raise ValueError("timeline: некорректный ключ или тип события")

    today = _day(as_of, "as_of")
    dated = _single(dates, event_id, "dates")
    cutoff = _single(cutoffs, event_id, "cutoffs")
    effective = _day(row.get("effective"), "terms.effective")
    _agree(effective, _optional_day(dated, "effective_date"), "effective_date")
    _agree(effective, _optional_day(cutoff, "merger_effective_date"), "merger_effective_date")

    previous_trade = _optional_day(dated, "confirmed_last_trade")
    inactive = _agree(
        _optional_day(dated, "first_inactive_regular_session"),
        _optional_day(cutoff, "first_inactive_regular_session"),
        "first_inactive_regular_session",
    )
    otc_marks = _otc_marks(otc, event_id, today)
    inactive_evidence = UNKNOWN
    if _arrived(inactive, today):
        if (inactive, PRE_HALT) in otc_marks:
            inactive = None
            inactive_evidence = "PRE_HALT_TRADE_ON_REPORTED_INACTIVE_DATE"
        else:
            inactive_evidence = "FULL_REGULAR_SESSION_CONFIRMED"

    economic = None
    economic_evidence = UNKNOWN
    if kind == "CONVERSION":
        economic = _optional_day(cutoff, "economic_inactive_from_session")
        if economic is not None and economic < effective:
            raise ValueError("экономическая граница до даты конверсии")
        if _arrived(economic, today):
            economic_evidence = "SESSION_BOUNDARY_IN_CUTOFFS"
        if economic is None and inactive is not None and effective < inactive <= today:
            economic = inactive
            economic_evidence = "DATED_CONVERSION_BY_LATER_INACTIVE_SESSION"

    evidence = {mark for observed, mark in otc_marks if observed == today}
    if _fund_mark(funds, event_id, today):
        evidence.add(FUND_MARK)
    if _optional_day(cutoff, "last_positive_prc_date") == today:
        evidence.add(ARCHIVE_MARK)
    if previous_trade == today:
        evidence.add(TRADE_DATE)
    mark_kind = next((mark for mark in MARK_ORDER if mark in evidence), UNKNOWN)

    return {
        "economic_from": _visible(economic, today),
        "inactive_from": _visible(inactive, today),
        "mark_kind": mark_kind,
        "economic_evidence": economic_evidence,
        "inactive_evidence": inactive_evidence,
        "mark_evidence": sorted(evidence),
    }
