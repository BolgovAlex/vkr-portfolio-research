"""Доказательная граница обращения и допуск оценки старой бумаги."""

from datetime import date
from fractions import Fraction

UNKNOWN = "UNKNOWN"
FIELDS = ("inactive_from", "last_trade_date", "gap_close_usd", "gap_price_kind")
UNITS = ("session_date", "session_date", "USD_PER_OLD_SHARE", "price_kind")
FUND_VALUATION = "FUND_VALUATION"
PRIMARY_CLOSE = "PRIMARY_REGULAR_CLOSE"
TARGETS = {
    "GAP|AGC-200108|2001-08-29|CONVERSION": "AGC-200108",
    "GAP|HET-200801|2008-01-28|CONVERSION": "HET-200801",
    "GAP|CBE-201211|2012-11-30|CONVERSION": "CBE-201211",
}
FUND_NAMES = {"IVV", "IWB", "IWD", "IWF", "IWR"}


def historical_day(raw):
    if not isinstance(raw, str):
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    parsed = date.fromisoformat(raw)
    if parsed.isoformat() != raw or parsed > date(2021, 12, 31):
        raise ValueError("STOP дата вне допуска")
    return parsed


def _known_date(raw):
    return None if raw in ("", UNKNOWN) else historical_day(raw)


def _number(raw, positive=False):
    if not isinstance(raw, str):
        raise ValueError("STOP требуется точное число из строки")
    try:
        number = Fraction(raw)
    except ZeroDivisionError as exc:
        raise ValueError("STOP некорректная дробь") from exc
    if number < 0 or (positive and number == 0):
        raise ValueError("STOP отрицательное или неположительное число")
    return number


def _require(row, fields):
    if not isinstance(row, dict) or any(not isinstance(row.get(field), str) for field in fields):
        raise ValueError("STOP структура строки источника")


def _joined(term, bound):
    _require(term, ("event_id", "issue", "effective", "gap", "cash", "ratio", "successor"))
    _require(bound, (
        "event_id", "issue", "effective", "gap_start", "economic_from", "inactive_from",
        "exchange_suspension_date_in_cutoffs", "confirmed_last_trade",
    ))
    issue = TARGETS.get(term["event_id"])
    if (
        issue is None or term["issue"] != issue or bound["issue"] != issue
        or term["event_id"] != bound["event_id"]
        or term["event_id"] != f"GAP|{issue}|{term['effective']}|CONVERSION"
        or term["effective"] != bound["effective"] or term["gap"] != bound["gap_start"]
    ):
        raise ValueError("STOP выпуск, дата или ключ источника расходятся")
    if historical_day(term["effective"]) > historical_day(term["gap"]):
        raise ValueError("STOP пропуск предшествует конверсии вне схемы случая")
    return issue


def _checked_cutoff(term, bound, cutoff):
    if cutoff is None:
        raise ValueError("STOP нет исходного свидетельства о спорной фазе")
    _require(cutoff, (
        "event_id", "gap_start", "gap_end", "merger_effective_date", "economic_inactive_from_session",
        "exchange_suspension_date", "last_positive_prc_date", "first_inactive_regular_session", "status",
    ))
    if (
        cutoff["event_id"] != term["event_id"] or cutoff["gap_start"] != term["gap"]
        or cutoff["gap_end"] != term["gap"] or cutoff["merger_effective_date"] != term["effective"]
        or cutoff["economic_inactive_from_session"] != bound["economic_from"]
        or (cutoff["exchange_suspension_date"] or UNKNOWN) != bound["exchange_suspension_date_in_cutoffs"]
        or cutoff["last_positive_prc_date"] != bound["confirmed_last_trade"]
        or cutoff["first_inactive_regular_session"] or bound["inactive_from"] != UNKNOWN
    ):
        raise ValueError("STOP несовместимые границы прежнего выпуска")
    expected = {
        "HET-200801": "exchange_suspension_day_confirmed_full_session_unresolved",
        "AGC-200108": "same_day_merger_trade_cutoff_unresolved",
    }
    if cutoff["status"] != expected[term["issue"]]:
        raise ValueError("STOP прежний статус границы отличается")


def _checked_funds(term, records):
    funds = {}
    for row in records:
        _require(row, ("event_id", "as_of_date", "prior_as_of_date", "currency", "fund", "unit_price", "prior_unit_price"))
        if (
            row["event_id"] != term["event_id"] or row["as_of_date"] != term["gap"]
            or historical_day(row["prior_as_of_date"]) >= historical_day(row["as_of_date"])
            or row["currency"] != "USD" or row["fund"] in funds or row["fund"] not in FUND_NAMES
        ):
            raise ValueError("STOP подмена выпуска, даты или вида фондовой оценки")
        _number(row["unit_price"], positive=True)
        _number(row["prior_unit_price"], positive=True)
        funds[row["fund"]] = row
    if set(funds) != FUND_NAMES:
        raise ValueError("STOP неполный набор оценок CBE")
    return [funds[name] for name in sorted(funds)]


def _patch(case_id, field, old, new, unit, evidence_id=UNKNOWN):
    status = "UNKNOWN" if new == UNKNOWN else "DOCUMENTED"
    return {
        "case_id": case_id, "field": field, "old": old or UNKNOWN, "new": new,
        "unit": unit, "status": status, "evidence_id": evidence_id,
        "known_at": UNKNOWN, "scope": "RETROSPECTIVE",
    }


def make_patches(term, bound, cutoff, funds):
    """Выпустить четыре решения на событие из допущенных открытых строк."""
    issue = _joined(term, bound)
    economic = historical_day(bound["economic_from"])
    if economic <= historical_day(term["gap"]):
        raise ValueError("STOP переданная экономическая граница спорной сессии изменилась")
    accepted = []
    documented = {}
    if issue == "CBE-201211":
        if cutoff is not None or historical_day(bound["inactive_from"]) <= historical_day(term["gap"]):
            raise ValueError("STOP несовместимая исходная граница CBE")
        accepted = _checked_funds(term, funds)
        documented["inactive_from"] = (bound["inactive_from"], "CBE-BOUNDS")
        documented["gap_price_kind"] = (FUND_VALUATION, "CBE-FUND-VALUATIONS")
    else:
        if funds:
            raise ValueError("STOP оценки относятся к другому выпуску")
        _checked_cutoff(term, bound, cutoff)
    old = (bound["inactive_from"], bound["confirmed_last_trade"], UNKNOWN, UNKNOWN)
    rows = []
    for field, unit, prior in zip(FIELDS, UNITS, old, strict=True):
        value, source = documented.get(field, (UNKNOWN, UNKNOWN))
        rows.append(_patch(term["event_id"], field, prior, value, unit, source))
    return rows, accepted


def availability(term, bound, admitted_patches, patches, as_of):
    """Проверить применение патча на открытии и допуск цены спорной сессии."""
    _joined(term, bound)
    observation = historical_day(as_of)
    gap = historical_day(term["gap"])
    if observation < gap:
        raise ValueError("STOP проверка фазы задана до спорного интервала")
    expected = {row["field"]: row for row in admitted_patches}
    if len(expected) != len(admitted_patches) or set(expected) != set(FIELDS):
        raise ValueError("CONFLICT допущенный набор решений неоднозначен")
    actual = {}
    for row in patches:
        field = row["field"]
        if field in actual or field not in expected or row != expected[field] or row["case_id"] != term["event_id"]:
            raise ValueError("CONFLICT патч отличается от допущенного выпуска, поля или основания")
        actual[field] = row
    if set(actual) != set(FIELDS):
        raise ValueError("STOP неполный набор решений о торговой фазе")

    updated = {
        field: row["new"] for field, row in actual.items() if row["status"] == "DOCUMENTED"
    }
    inactive = _known_date(updated.get("inactive_from", bound["inactive_from"]))
    market_closed = inactive is not None and observation >= inactive
    economic = historical_day(bound["economic_from"])
    replaced = observation >= economic
    kind = updated.get("gap_price_kind", UNKNOWN) if observation == gap else UNKNOWN
    regular = (
        observation == gap and not market_closed and kind == PRIMARY_CLOSE
        and "gap_close_usd" in updated
    )
    close = _number(updated["gap_close_usd"], positive=True) if regular else None
    suspension = _known_date(bound["exchange_suspension_date_in_cutoffs"])
    if market_closed:
        phase = "NO_REGULAR_TRADING"
    elif suspension == observation:
        phase = "SUSPENSION_DAY_TIME_UNKNOWN"
    else:
        phase = UNKNOWN

    if replaced:
        old_sale_gate = "STOP_REPLACED"
    elif market_closed:
        old_sale_gate = "STOP_NO_REGULAR_TRADING"
    else:
        old_sale_gate = "STOP_UNCONFIRMED_PHASE"
    return {
        "case_id": term["event_id"],
        "date": as_of,
        "economic_state_at_open": "REPLACED" if replaced else "PENDING",
        "old_regular_market_at_open": phase,
        "old_sale_gate": old_sale_gate,
        "old_available": 0 if replaced or market_closed else None,
        "gap_price_kind": kind,
        "gap_close_usd": close,
        "regular_close_usable": regular,
        "suspension_date_with_unknown_time": suspension.isoformat() if suspension else UNKNOWN,
        "prior_positive_price_reference_date": bound["confirmed_last_trade"] or UNKNOWN,
        "cash_claim_usd_per_old_share": _number(term["cash"]) if replaced else None,
        "successor_claim_per_old_share": _number(term["ratio"]) if replaced else None,
        "successor": term["successor"] if replaced else "",
        "free_cash_delta_from_test": 0,
        "successor_available_delta_from_test": 0,
        "execution_allowed": False,
        "signal_use": "STOP",
    }
