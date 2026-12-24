"""Проверка посессионного ответа перед единой фиксацией двух снимков"""

from dataclasses import dataclass, replace

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r30.results.sol_2.bridge import SnapshotPin, Snapshots
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r31.results.sol_2 import rolling, source

from . import pinned


SOURCE_FIELDS = {"signal", "date", "security_id", "event_type", "basis_failure",
                 "cash_failure", "usability", "cash_per_share_usd", "scheduled_date"}


@dataclass(frozen=True)
class CheckedDay:
    terms: bytes | None
    records: int
    admitted: int
    blocked: tuple[tuple[str, str], ...]
    reply_matches: bool
    issues: tuple[dict, ...]


def window_for(bridge, slot, date):
    ledger.require(isinstance(slot, dict) and bridge.slots.get((slot.get("slot"),)) == slot
                   and slot.get("authorization") == "NOT_GRANTED", "schedule", "slot_not_pinned", date=date)
    window = bridge.grid.window(slot["signal"], slot["model"], bridge.mode)
    r27.require(ledger.valid_day(date) and date in bridge.bundle.catalog.sessions[window.signal],
                window, "schedule", "session_outside_slot", date=date)
    return window


def current_source(bridge, window, date, raw, expected):
    anchor = pinned.days(bridge.root).get((window.signal, date))
    r27.require(anchor is not None, window, "source_day", "unlisted_source_session", "UNKNOWN", date=date)
    r27.require(raw is not None, window, "source_day", "missing_source_document", "UNKNOWN", date=date)
    r27.check_digest(expected, window, "source_day", raw)
    r27.require(expected == anchor["source_sha256"], window, "source_day", "source_day_pin_not_in_manifest", date=date)
    doc = decode(raw)
    r27.require(set(doc) == {"signal", "date", "events"} and (doc["signal"], doc["date"]) == (window.signal, date)
                and isinstance(doc["events"], list) and int(anchor["records"]) == len(doc["events"]),
                window, "source_day", "source_day_context_or_count", date=date)
    rows, previous = doc["events"], None
    for row in rows:
        r27.require(isinstance(row, dict) and all(isinstance(row.get(k), str) for k in SOURCE_FIELDS),
                    window, "source_day", "invalid_source_event_shape", date=date)
        sid, kind = key = row["security_id"], row["event_type"]
        r27.require((row["signal"], row["date"]) == (window.signal, date) and sid and kind and
                    (previous is None or previous < key),
                    window, "source_day", "source_event_key_or_order", date=date, security_id=sid, type=kind)
        previous = key
    return rows


def from_rows(bridge, window, date, rows):
    terms, blocked = [], []
    gate = bridge.bundle.window
    for row in rows:
        sid, kind = row["security_id"], row["event_type"]
        try:
            gate.base_gate(row)
        except gate.Stop:
            blocked.append((sid, kind))
            continue
        terms.append(dict(security_id=sid, origin=date, known_on=date,
                          planned=row["scheduled_date"], per_share=row["cash_per_share_usd"]))
    data = source.pack(window.signal, date, terms)
    rolling.session_terms(window, date, data, digest(data), test_only=False)
    return data, len(terms), tuple(blocked)


def response_issues(window, date, result, terms, blocked):
    def issue(reason, **key):
        return assembly.issue(window, date, "STOP", "provider", reason, **key)

    if not isinstance(result, dict) or set(result) != {"terms", "blocked"}:
        return [issue("invalid_provider_response")]
    notes = []
    supplied = result["blocked"]
    if (not isinstance(supplied, list) or not all(isinstance(p, (list, tuple)) and len(p) == 2 and
            all(isinstance(v, str) and v for v in p) for p in supplied) or tuple(map(tuple, supplied)) != blocked):
        notes.append(issue("provider_blocked_keys_mismatch"))
    raw = result["terms"]
    if isinstance(raw, bytes) and raw == terms:
        return notes
    try:
        wanted = decode(terms)
        got = decode(raw)
        term_list = got.pop("terms")
        expected = wanted.pop("terms")
        if wanted != got:
            return [*notes, issue("provider_terms_context_mismatch")]
        if not isinstance(term_list, list):
            return [*notes, issue("invalid_provider_term_rows")]
        actual_keys = []
        for row in term_list:
            if (not isinstance(row, dict) or set(row) != rolling.TERM_FIELDS or
                    not isinstance(row["security_id"], str) or not isinstance(row["origin"], str)):
                return [*notes, issue("invalid_provider_term_rows")]
            actual_keys.append((row["security_id"], row["origin"]))
        expected_keys = [(row["security_id"], row["origin"]) for row in expected]
        if len(set(actual_keys)) != len(actual_keys):
            return [*notes, issue("provider_duplicate_term_key")]
        if actual_keys != expected_keys:
            return [*notes, issue("provider_term_keys_or_order_mismatch")]
        for original, received in zip(expected, term_list, strict=True):
            if original != received:
                notes.append(issue("provider_term_values_mismatch", security_id=original["security_id"],
                                   origin=original["origin"]))
        return notes or [issue("provider_terms_bytes_mismatch")]
    except (ValueError, KeyError, TypeError):
        return [*notes, issue("invalid_provider_terms_bytes")]


def check_source(bridge, slot, date, source_day, source_sha256, provider):
    """Проверить поставщика на одной дате без чтения счета, цен или другой сессии"""
    window = window_for(bridge, slot, date)
    rows = current_source(bridge, window, date, source_day, source_sha256)
    terms, admitted, blocked = from_rows(bridge, window, date, rows)
    source_stops = [assembly.issue(window, date, "STOP", "accrual", "source_stop_before_quantity",
                                  security_id=sid, type=kind, origin=date, source_status="STOP")
                    for sid, kind in blocked]
    confirmed = None
    try:
        answer = provider(dict(slot), date, source_day, source_sha256)
    except Exception:
        faults = [assembly.issue(window, date, "STOP", "provider", "provider_refused")]
    else:
        if isinstance(answer, dict):
            answer = dict(answer)
        faults = response_issues(window, date, answer, terms, blocked)
        if not faults:
            confirmed = answer["terms"]
    return CheckedDay(confirmed, len(rows), admitted, blocked, not faults, tuple(source_stops + faults))


def advance(bridge, slot, date, snapshots, prior, *, source_day, source_sha256, provider, quote,
            execution=None, execution_pin=None):
    """Вернуть результат R31 или исходную пару с последним подтвержденным закрытием"""
    context = {key: slot.get(key, "") if isinstance(slot, dict) else "" for key in ("path", "model", "signal")}
    verified = False

    def stopped(issues):
        through = prior.date if verified else "UNKNOWN"
        records = tuple(row | dict(context, date=date, through=through) for row in issues)
        return rolling.RollingDay(assembly.status_of(records), through, snapshots=snapshots,
                                  pin=prior if verified else None, issues=records)

    try:
        window = window_for(bridge, slot, date)
        slot = dict(slot)
        r27.require(isinstance(prior, SnapshotPin), window, "checkpoint", "missing_snapshot_pin", "UNKNOWN", date=date)
        r27.check_digest(prior.queue_sha256, window, "queue", snapshots.queue)
        test_only = decode(snapshots.queue)["scope"] == "SYNTHETIC"
        rolling.locked_open_terms(bridge, window, slot, date, snapshots, prior, test_only=test_only, synthetic=False)
        verified = True
        checked = check_source(bridge, slot, date, source_day, source_sha256, provider)
        if checked.issues:
            return stopped(checked.issues)
        result = rolling.advance_day(bridge, slot, date, snapshots, prior, source_terms=checked.terms,
                                     source_sha256=digest(checked.terms), quote=quote, execution=execution,
                                     execution_pin=execution_pin, test_only=test_only, synthetic=False)
    except ledger.LedgerError as error:
        return stopped((error.issue,))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ZeroDivisionError) as error:
        return stopped((dict(status="STOP", action="day_input", reason=getattr(error, "reason", "invalid_day_input")),))

    if not result.committed:
        return replace(result, through=prior.date, snapshots=snapshots, pin=prior, handoff=None)
    closed, pin = result.snapshots, result.pin
    valid_pair = (
        result.status == "PASS" and result.through == date
        and isinstance(closed, Snapshots) and isinstance(pin, SnapshotPin)
        and (pin.path, pin.model, pin.signal, pin.slot, pin.date) ==
            (slot["path"], slot["model"], slot["signal"], slot["slot"], date)
        and isinstance(closed.account, bytes) and isinstance(closed.queue, bytes)
        and pin.account_sha256 == digest(closed.account) != prior.account_sha256
        and pin.queue_sha256 == digest(closed.queue) != prior.queue_sha256
    )
    if not valid_pair:
        return stopped((dict(status="STOP", action="checkpoint", reason="incomplete_result_pair"),))
    return result
