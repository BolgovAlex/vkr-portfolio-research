"""Датированные кандидаты прав и диагностические связи с путями"""

from collections import defaultdict
from datetime import date, datetime, timezone
from fractions import Fraction


PATH_KEY = ("signal_date", "security_id")
EVENT_KEY = ("security_id", "date", "event_type")
SOURCE_EVENT_KEY = ("signal_date", *EVENT_KEY)
SIGNATURE = ("event_status", "payable_on", "cash_failure", "basis_failure")
CASH_OK = "cash_amount_and_payable_supported"
SPLIT_OK = "quantity_split_with_document"
OUTSIDE = "payment_outside_development"
COMPLETE = "complete_conditional_holder_path"
CENSORED = "censored_at_development_end"
ENTRY_EVENT_GAPS = {
    "unresolved_cash_amount_or_payment",
    "unresolved_basis_distribution_or_multiple_actions",
}
EVIDENCE = {
    "CONFLICT": "Датированный идентификатор события и версии первичных условий",
    "CASH_TERMS_UNKNOWN": "Номинал на акцию в единице того времени и плановый срок",
    "BASIS_UNKNOWN": "Переход выпуска, класс, коэффициент, база и денежный остаток",
    "OUTSIDE_DEVELOPMENT": "Плановый срок и подтверждение погашения за границей разработки",
    "NONSTANDARD_DISTRIBUTION": "Условия специального распределения и правило оценки",
    "IDENTITY_OPEN": "Идентификатор исходного события и связь всех наблюдений с ним",
}


class InputIssue(ValueError):
    def __init__(self, source, key, reason, status="STOP"):
        self.record = {"status": status, "source": source, "key": str(key), "reason": reason}
        super().__init__(f"{status} {source} {key} {reason}")


def require(ok, source, key, reason, status="STOP"):
    if not ok:
        raise InputIssue(source, key, reason, status)


def index(rows, columns, source):
    result = {}
    for row in rows:
        key = tuple(row.get(k) for k in columns)
        require(all(k not in (None, "") for k in key), source, key, "MISSING_KEY")
        require(key not in result, source, key, "DUPLICATE_KEY")
        result[key] = row
    return result


def stamp(value, source, key, optional=False):
    if optional and value in (None, ""):
        return None
    try:
        valid = date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        valid = False
    require(valid, source, key, "INVALID_DATE")
    return value


def bit(value, source, key):
    if value in ("", None):
        return None
    require(value in ("0", "1"), source, key, "INVALID_FLAG")
    return int(value)


def count(value, source, key):
    if value in ("", None):
        return None
    try:
        n = Fraction(value)
    except (ValueError, ZeroDivisionError, TypeError) as error:
        raise InputIssue(source, key, "INVALID_COUNT") from error
    require(n >= 0 and n.denominator == 1, source, key, "INVALID_COUNT")
    return int(n)


def _utc(value):
    try:
        result = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise InputIssue("cohorts", "timestamp", "INVALID_COHORT_TIME") from error
    require(result.tzinfo is not None, "cohorts", value, "TIME_ZONE_REQUIRED")
    return result.astimezone(timezone.utc)


def candidates_at(signal_date, as_of_utc, cohorts, signals):
    """Только датированный состав, без допуска по ценам и событиям пути"""
    stamp(signal_date, "signals", signal_date)
    snapshot = index((r for r in cohorts if r["signal_date"] == signal_date), ("signal_date",), "cohorts")
    row = snapshot.get((signal_date,))
    if row is None or not row["signal_at_utc"] or _utc(row["signal_at_utc"]) > _utc(as_of_utc):
        return {"status": "UNKNOWN", "keys": (), "reason": "NO_DATED_COHORT_AT_CUTOFF"}
    candidates = index((r for r in signals if r["signal_date"] == signal_date), PATH_KEY, "signals")
    admitted = count(row["original_admitted"], "cohorts", signal_date)
    quarantined = count(row["quarantined_admissions"], "cohorts", signal_date)
    if admitted is None or quarantined is None:
        return {"status": "UNKNOWN", "keys": (), "reason": "COHORT_DENOMINATOR_UNKNOWN"}
    require(admitted - quarantined == len(candidates), "cohorts", signal_date, "COHORT_KEY_COUNT_MISMATCH")
    return {"status": "CONDITIONAL", "keys": tuple(sorted(k[1] for k in candidates)), "reason": ""}


def _after(later, boundary):
    return int(later > boundary) if later is not None and boundary is not None else None


def _basis(row):
    state = row["event_status"]
    if state == SPLIT_OK and row["cash_failure"] == row["basis_failure"] == 0:
        return "CONDITIONAL_QUANTITY"
    if state == OUTSIDE:
        return "OUTSIDE_DEVELOPMENT"
    if state == "primary_distribution_outside_simple_cash_ledger":
        return "NONSTANDARD_DISTRIBUTION"
    if row["basis_failure"] == 1 or state == "unresolved_basis_distribution_or_multiple_actions":
        return "BASIS_UNKNOWN"
    if state == CASH_OK and row["payable_on"] and row["cash_failure"] == row["basis_failure"] == 0:
        return "CONDITIONAL_CASH"
    return "CASH_TERMS_UNKNOWN"


def _link(raw, path, return_month):
    signal, sid, actual, kind = (raw[k] for k in SOURCE_EVENT_KEY)
    key = signal, sid, actual, kind
    at = stamp(actual, "events", key)
    pay = stamp(raw["payable_on"], "events", key, True)
    require(pay is None or pay >= at, "events", key, "PAYABLE_PRECEDES_EVENT")
    entry = path["entry"]
    end = path["end"]
    if entry is not None:
        require(at >= entry, "events", key, "EVENT_PRECEDES_ENTRY")
    if end is not None:
        require(at <= end, "events", key, "EVENT_AFTER_CLOSED_PATH")
    placement = ("ENTRY" if at == entry else "END" if at == end else
                 "PATH_END_UNKNOWN" if end is None else "INSIDE")
    result = {
        "signal_date": signal, "security_id": sid, "date": at, "event_type": kind,
        "event_status": raw["event_status"], "payable_on": pay,
        "cash_failure": bit(raw["cash_failure"], "events", key), "basis_failure": bit(raw["basis_failure"], "events", key),
        "path_entry": entry, "path_end": end, "path_status": path["path_status"], "placement": placement,
        "quote_status": path["quote_status"], "entry_event_status": path["entry_event_status"],
        "label_quarantine": path["label_quarantine"],
        "return_month": return_month,
        "after_event_month": _after(pay[:7] if pay else None, at[:7]),
        "after_event_year": _after(pay[:4] if pay else None, at[:4]),
        "after_return_month": _after(pay[:7] if pay else None, return_month),
        "after_return_year": _after(pay[:4] if pay else None, return_month[:4] if return_month else None),
        "after_path_end": _after(pay, end),
        "actual_available_at": None, "actual_availability_status": "UNKNOWN",
    }
    result["observed_basis"] = _basis(result)
    return result


def _candidate(key, links):
    conflicting = [k for k in SIGNATURE if len({r[k] for r in links}) > 1]
    bases = {r["observed_basis"] for r in links}
    basis = "CONFLICT" if conflicting or len(bases) > 1 else next(iter(bases))
    pay = links[0]["payable_on"] if basis == "CONDITIONAL_CASH" else None
    return {
        **dict(zip(EVENT_KEY, key, strict=True)), "observations": len(links), "repeat_rows": len(links) - 1,
        "first_signal": min(r["signal_date"] for r in links), "last_signal": max(r["signal_date"] for r in links),
        "conflict": int(bool(conflicting) or len(bases) > 1), "conflict_fields": "|".join(conflicting),
        "basis_status": basis, "candidate_payable_on": pay,
        "observed_payable_dates": "|".join(sorted({r["payable_on"] for r in links if r["payable_on"]})),
        "potential_after_event_month": _after(pay[:7] if pay else None, key[1][:7]),
        "potential_after_event_year": _after(pay[:4] if pay else None, key[1][:4]),
        "links_after_path_end": sum(r["after_path_end"] == 1 for r in links) if pay else None,
        "links_payable_or_path_end_unknown": sum(r["after_path_end"] is None for r in links),
        "identity_status": "REPEAT_IDENTITY_UNVERIFIED" if len(links) > 1 else "CANDIDATE",
        "nominal_micro": None, "actual_payment_at": None, "available_at": None, "availability_status": "UNKNOWN",
        "term_gap": int(basis not in ("CONDITIONAL_CASH", "CONDITIONAL_QUANTITY")),
        "evidence": EVIDENCE.get(basis, "") or (EVIDENCE["IDENTITY_OPEN"] if len(links) > 1 else ""),
    }


def build_registry(paths, events, returns):
    path_map = index(paths, PATH_KEY, "paths")
    normalized, links, grouped, by_path = {}, [], defaultdict(list), defaultdict(list)
    for key, raw in path_map.items():
        signal = stamp(key[0], "paths", key)
        a = stamp(raw["entry"], "paths", key, True)
        b = stamp(raw["end"], "paths", key, True)
        require(a is None or (signal < a and (b is None or b >= a)), "paths", key, "INVALID_PATH_DATES")
        normalized[key] = {
            **raw, "entry": a, "end": b,
            "unpriced_days": count(raw["unpriced_days"], "paths", key),
            "blocked_events": count(raw["blocked_events"], "paths", key),
            "label_quarantine": bit(raw["label_quarantine"], "paths", key),
        }
    for key, raw in index(events, SOURCE_EVENT_KEY, "events").items():
        linked = key[:2]
        require(linked in normalized, "events", key, "NO_PARENT_PATH")
        row = _link(raw, normalized[linked], returns.get(linked[0][:7]))
        links.append(row)
        grouped[key[1:]].append(row)
        by_path[linked].append(row)
    events_by_key = {key: _candidate(key, grouped[key]) for key in sorted(grouped)}
    return normalized, events_by_key, links, by_path
