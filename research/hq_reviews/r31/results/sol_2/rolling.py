"""Подготовить условия к одной сессии и провести ее через учет R30"""

from dataclasses import dataclass

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27
from research.hq_reviews.r28.results.sol_2 import assembly
from research.hq_reviews.r30.results.sol_2.bridge import DayResult, SnapshotPin
from research.hq_reviews.r30.results.sol_2.pinned import decode, digest
from research.hq_reviews.r30.results.terra_b.session import step


DOCUMENT_FIELDS = {"signal", "date", "scope", "authorization", "complete", "terms"}
TERM_FIELDS = {"security_id", "origin", "known_on", "planned", "per_share"}


@dataclass(frozen=True)
class RollingDay(DayResult):
    source_terms_sha256: str = ""
    origin_tape_sha256: str = ""
    carried_terms: int = 0
    session_terms: int = 0


def locked_open_terms(bridge, window, slot, date, snapshots, prior, *, test_only, synthetic):
    """Взять условия открытого права из ранее закрепленной очереди и сверить пару"""
    r27.require(isinstance(prior, SnapshotPin), window, "checkpoint", "missing_snapshot_pin",
                "UNKNOWN", date=date)
    r27.require(type(test_only) is bool and type(synthetic) is bool and (not synthetic or test_only),
                window, "day_terms", "synthetic_permission_requires_test_only", date=date)
    r27.check_digest(prior.queue_sha256, window, "queue", snapshots.queue)
    doc = decode(snapshots.queue)
    r27.require((doc["scope"] == "SYNTHETIC") == test_only,
                window, "checkpoint", "queue_scope_and_test_mode_mismatch", date=date)
    result = {}
    for row in doc["ledger_state"]["rights"]:
        if row["status"] != "OPEN":
            continue
        sid, origin = row["security_id"], row["origin"]
        r27.require(ledger.valid_day(origin) and origin <= prior.date, window, "rights",
                    "future_open_right_in_prior_queue", date=date, security_id=sid, origin=origin)
        key = window.model, sid, origin
        r27.require(key not in result, window, "rights", "duplicate_open_right_terms",
                    date=date, security_id=sid, origin=origin)
        result[key] = row["scheduled_date"], ledger.money(row["per_share_usd"])
    bridge.opening(slot, window, date, snapshots, prior, result, synthetic)
    return result


def session_terms(window, date, raw, expected, *, test_only):
    """Принять только независимо закрепленную опись условий текущей сессии"""
    r27.require(raw is not None, window, "day_terms", "missing_session_terms", "UNKNOWN", date=date)
    r27.check_digest(expected, window, "session_terms", raw)
    doc = decode(raw)
    r27.require(set(doc) == DOCUMENT_FIELDS and (doc["signal"], doc["date"]) == (window.signal, date) and
                doc["authorization"] == "NOT_GRANTED" and isinstance(doc["terms"], list) and
                (doc["scope"] == "SOURCE" or test_only and doc["scope"] == "TEST_ONLY"),
                window, "day_terms", "session_terms_context_or_shape", date=date)
    r27.require(doc["complete"] is True, window, "day_terms", "unproved_session_term_completeness",
                "UNKNOWN", date=date)
    result = {}
    for row in doc["terms"]:
        r27.require(isinstance(row, dict) and set(row) == TERM_FIELDS, window, "day_terms",
                    "invalid_origin_term", date=date)
        sid, origin, known = row["security_id"], row["origin"], row["known_on"]
        where = dict(date=date, security_id=sid, origin=origin)
        r27.require(isinstance(sid, str) and sid and origin == date and ledger.valid_day(known),
                    window, "day_terms", "origin_term_key_or_known_date", **where)
        r27.require(known <= date, window, "day_terms", "origin_term_not_yet_available", "UNKNOWN", **where)
        key = window.model, sid, origin
        r27.require(key not in result, window, "day_terms", "duplicate_session_origin_term", **where)
        planned, raw_rate = row["planned"], row["per_share"]
        r27.require(raw_rate not in (None, "", "UNKNOWN"), window, "day_terms", "unproved_per_share_rate",
                    "UNKNOWN", **where)
        r27.require(planned not in (None, "", "UNKNOWN"), window, "day_terms", "unproved_payment_date",
                    "UNKNOWN", **where)
        try:
            rate = ledger.money(raw_rate) if isinstance(raw_rate, str) else None
        except (ValueError, ZeroDivisionError):
            rate = None
        r27.require(rate is not None and rate >= 0 and ledger.valid_day(planned) and planned >= origin,
                    window, "day_terms", "invalid_per_share_rate_or_payment_date", **where)
        result[key] = planned, rate
    return result


def origin_tape(entries):
    rows = (dict(model=model, date=origin, security_id=sid, type=ledger.ENTITLEMENT,
                 origin=origin, planned=planned, per_share=ledger.text(rate))
            for (model, sid, origin), (planned, rate) in sorted(entries.items()))
    return r27.encode_csv(assembly.TERM_FIELDS, rows)


def advance_day(bridge, slot, date, snapshots, prior, *, source_terms, source_sha256, quote,
                execution=None, execution_pin=None, handle_day=step, test_only=False, synthetic=False,
                proof=None, proof_sha256=None):
    """Заменить вход origin_tape R30 текущими условиями и ранее принятыми правами"""
    where = {k: slot.get(k, "") if isinstance(slot, dict) else "" for k in ("path", "model", "signal")}
    previous = prior.date if isinstance(prior, SnapshotPin) else ""
    verified = False
    source_pin = ""

    def keyed(issue):
        context = dict(where, date=date, through=previous)
        reported = {f"reported_{name}": issue[name] for name in ("path", "model", "signal", "date")
                    if name in issue and issue[name] != context[name]}
        return issue | context | reported

    def stopped(issue):
        return RollingDay(issue["status"], previous, snapshots=snapshots if verified else None,
                          pin=prior if verified else None, issues=(keyed(issue),), source_terms_sha256=source_pin)

    try:
        if not isinstance(slot, dict) or bridge.slots.get((slot.get("slot"),)) != slot:
            return stopped(dict(status="STOP", action="schedule", reason="slot_not_pinned"))
        slot = dict(slot)
        window = bridge.grid.window(slot["signal"], slot["model"], bridge.mode)
        carry = locked_open_terms(bridge, window, slot, date, snapshots, prior,
                                  test_only=test_only, synthetic=synthetic)
        verified = True
        if not synthetic and (proof is not None or proof_sha256 is not None):
            return stopped(dict(status="STOP", action="day_terms", reason="proof_requires_synthetic_mode"))
        today = session_terms(window, date, source_terms, source_sha256, test_only=test_only)
        source_pin = source_sha256
        tape = origin_tape(carry | today)
    except ledger.LedgerError as error:
        return stopped(error.issue)
    except (ValueError, KeyError, TypeError, AttributeError, OSError, ZeroDivisionError) as error:
        return stopped(dict(status="STOP", action="day_terms", reason=getattr(error, "reason", "invalid_term_input")))

    def handle(root, bound_slot, day, day_sha256, queue, positions, phase, *, synthetic):
        extra = dict(proof=proof, proof_sha256=proof_sha256) if synthetic else {}
        return handle_day(root, bound_slot, day, day_sha256, queue, positions, phase,
                          synthetic=synthetic, **extra)

    result = bridge.advance_day(slot, date, snapshots, prior, quote=quote, handle_day=handle,
                                origin_tape=tape, origin_sha256=digest(tape), execution=execution,
                                execution_pin=execution_pin, synthetic=synthetic, expected_evidence_sha256=proof_sha256)
    payload = vars(result) | {"issues": tuple(keyed(row) for row in result.issues)}
    return RollingDay(**payload, source_terms_sha256=source_pin, origin_tape_sha256=digest(tape),
                      carried_terms=len(carry), session_terms=len(today))
