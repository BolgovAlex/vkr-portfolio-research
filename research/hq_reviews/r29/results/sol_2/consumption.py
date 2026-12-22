"""Передача условий Terra B в учет одного окна R28"""

from copy import deepcopy
from dataclasses import dataclass
from functools import cached_property
from hashlib import sha256
from pathlib import Path
import re

from research.hq_reviews.r26.results.sol_2 import month_ledger as ledger
from research.hq_reviews.r27.results.sol_2 import window as r27
from research.hq_reviews.r28.results.sol_2 import assembly

from . import pinned


SKIP = "SKIP_NEW_ACCRUAL_CONDITIONAL"
KEY = ("model", "signal", "date", "security_id", "type", "origin")
NATIVE_KEY = ("model", "signal", "date", "security_id", "event_type", "origin")
RESOLVED = (*KEY, "path", "source_status", "action", "action_status", "reason",
            "scope", "queue_sha256", "proof_sha256")
INPUT_ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError)


@dataclass(frozen=True)
class EvidencePin:
    path: str
    model: str
    signal: str
    date: str
    previous_date: str
    queue_sha256: str
    evidence_sha256: str


@dataclass(frozen=True)
class Consumption(assembly.Assembly):
    path: str = ""
    slot: str = ""
    conditions: tuple[dict, ...] = ()


def digest(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def row_key(row, fields):
    if isinstance(row, dict) and all(isinstance(row.get(name), str) and row[name] for name in fields):
        return tuple(row[name] for name in fields)
    return None


def index_report(rows, fields, expected):
    """Список обязан содержать не более одной строки на ожидаемый полный ключ"""
    if not isinstance(rows, (list, tuple)):
        return {}, "invalid_condition_list"
    found = {}
    for row in rows:
        key = row_key(row, fields)
        if key not in expected:
            return {}, "foreign_or_invalid_condition_key"
        if key in found:
            return {}, "duplicate_condition_key"
        found[key] = row
    return found, ""


def native_feed(window, day, value):
    """Отдельно передать суммы и условия, а при отказе сохранить его причину"""
    events, terms = value.get("events"), value.get("event_terms")
    reasons = []
    safe = []
    for rows in (events, terms):
        if not isinstance(rows, (list, tuple)):
            rows = (None,)
        accepted = tuple(row for row in rows if row_key(row, assembly.EVENT_KEY))
        if len(rows) != len(accepted):
            reasons.append("invalid_terra_b_event_rows")
        safe.append(accepted)
    if value.get("status") != "CONDITIONAL" or value.get("last_closed_date") != day:
        stop = value.get("stop")
        detail = stop.get("reason") if isinstance(stop, dict) else None
        reasons.append(detail if isinstance(detail, str) and detail else "unclosed_terra_b_session")
    amounts, terms = safe
    return assembly.EventDay(window.model, window.signal, day, amounts, terms, (), not reasons), reasons


def has_new_entitlement(feed, sid, day):
    return any(isinstance(row, dict) and
               (row.get("security_id"), row.get("type"), row.get("origin")) == (sid, ledger.ENTITLEMENT, day)
               for row in (*feed.events, *feed.event_terms))


class EventAdapter:
    def __init__(self, root, slot, window, expected, pins, evidence_for_day, resolve, synthetic, positions):
        self.root, self.slot, self.window = root, slot, window
        self.expected, self.pins = expected, pins
        self.evidence_for_day, self.resolve = evidence_for_day, resolve
        self.synthetic, self.positions = synthetic, positions
        self.log, self.failures = [], []

    def attest(self, day, previous, native, expected, raw):
        pin = self.pins.get(day)
        identity = (self.slot["path"], self.window.model, self.window.signal, day, previous)
        if not callable(self.resolve) or not callable(self.evidence_for_day):
            return {}, "missing_independent_resolver"
        if native.get("source_completeness") != "SYNTHETIC_ONLY":
            return {}, "terra_b_scope_not_synthetic"
        if not isinstance(pin, EvidencePin) or (
            pin.path, pin.model, pin.signal, pin.date, pin.previous_date
        ) != identity:
            return {}, "condition_pin_context_mismatch"
        if not digest(pin.queue_sha256) or any(row.get("asof") != previous or
                                              row.get("queue_sha256") != pin.queue_sha256 for row in raw.values()):
            return {}, "source_queue_mismatch"
        try:
            evidence = self.evidence_for_day(day)
            if not isinstance(evidence, bytes) or sha256(evidence).hexdigest() != pin.evidence_sha256:
                return {}, "evidence_hash_mismatch"
            resolved = self.resolve(self.root, dict(self.slot), pin.queue_sha256, deepcopy(native),
                                    evidence, pin.evidence_sha256)
        except Exception:
            return {}, "independent_resolver_refused"
        return index_report(resolved, KEY, expected)

    def observed(self, key, source, raw, resolved, defect, feed):
        row = dict(zip(KEY, key))
        day, sid, kind = key[2:5]
        pin = self.pins.get(day)
        reason = defect or source["baseline_reason"]
        status, action, scope, proof = "STOP", "STOP", "", ""
        if self.synthetic and not defect:
            if resolved is None:
                reason = "missing_condition_resolution"
            elif any(not isinstance(resolved.get(field), str) for field in RESOLVED) or not all(
                resolved[field] for field in ("action", "reason")
            ):
                reason = "invalid_resolved_condition_shape"
            elif (resolved["path"], resolved["source_status"], resolved["queue_sha256"]) != (
                self.slot["path"], source["source_status"], pin.queue_sha256,
            ):
                reason = "resolved_path_source_or_queue_mismatch"
            elif resolved["action_status"] in ("STOP", "UNKNOWN"):
                status, action, reason = (resolved[field] for field in ("action_status", "action", "reason"))
                scope, proof = resolved["scope"], resolved["proof_sha256"]
            elif not (resolved["action_status"] == "CONDITIONAL" and resolved["scope"] == "SYNTHETIC"
                      and resolved["action"] == SKIP and source["source_status"] == "STOP"
                      and kind == "dividends" and key[-1] == day and digest(resolved["proof_sha256"])):
                reason = "invalid_conditional_accrual"
            elif self.positions(day).get(sid, 0) != 0:
                reason = "account_pretrade_quantity_not_zero"
            elif has_new_entitlement(feed, sid, day):
                reason = "conditional_conflicts_with_new_entitlement"
            else:
                status, action, reason = "CONDITIONAL", SKIP, resolved["reason"]
                scope, proof = resolved["scope"], resolved["proof_sha256"]
        return dict(**row, path=self.slot["path"], source_status=source["source_status"],
                    source_reason=source["source_reason"], native_reason=raw.get("reason", ""),
                    action=action, action_status=status, reason=reason, scope=scope,
                    queue_sha256=pin.queue_sha256 if isinstance(pin, EvidencePin) else raw.get("queue_sha256", ""),
                    source_queue_sha256=raw.get("queue_sha256", ""),
                    proof_sha256=proof)

    def adapt(self, day, previous, value):
        expected = self.expected.get(day, {})
        if isinstance(value, assembly.EventDay):
            if not expected:
                return value
            # Старая форма может сообщить STOP, но сама по себе не допускает исключение
            feed, refusals = value, []
            raw, defect = {}, "missing_native_condition_result" if self.synthetic else ""
        else:
            if isinstance(value, dict):
                feed, refusals = native_feed(self.window, day, value)
                raw, defect = index_report(value.get("conditions"), NATIVE_KEY, expected)
            else:
                feed = assembly.EventDay(self.window.model, self.window.signal, day, (), (), (), False)
                raw, defect, refusals = {}, "missing_terra_b_result", ["missing_terra_b_result"]

        reasons = set(refusals)
        if not expected and defect:
            reasons.add(defect)
        self.failures.extend(assembly.issue(self.window, day, "STOP", "terra_b_window", reason)
                             for reason in sorted(reasons))

        resolved = {}
        if expected and not defect:
            if not isinstance(value, assembly.EventDay) and raw.keys() != expected.keys():
                defect = "missing_native_condition_key"
            elif any(raw[key].get("source_status") != expected[key]["source_status"] for key in raw):
                defect = "native_source_status_mismatch"
            elif self.synthetic:
                resolved, defect = self.attest(day, previous, value, expected, raw)

        decisions = [
            self.observed(key, source, raw.get(key, {}), resolved.get(key), defect, feed)
            for key, source in expected.items()
        ]
        self.log.extend(decisions)
        withheld = [row for row in decisions if row["action_status"] != "CONDITIONAL"]
        # R28 получает только действующие препятствия. Его проверка событий и цен не меняется
        return assembly.EventDay(feed.model, feed.signal, feed.date, feed.events, feed.event_terms,
                                 (*feed.conditions, *withheld), feed.complete and not reasons)


class Pretrade:
    def __init__(self, window, snapshot, files, trust):
        self.window, self.snapshot, self.files, self.trust = window, snapshot, files, trust

    @cached_property
    def opening(self):
        # Здесь снимок уже принят R28 до первого вызова адаптера
        return dict(self.snapshot["positions"])

    @cached_property
    def after(self):
        holdings = self.opening.copy()
        for trade in r27.bind_trades(self.window, self.files, self.trust, holdings):
            holdings[trade.security_id] = holdings.get(trade.security_id, 0) + trade.shares
        return holdings

    def at(self, day):
        return self.opening if day <= self.window.execution else self.after


def consume_window(root, slot, window, calendar, snapshot, files, trust, *, quote, event_day,
                   origin_tape, origin_sha256, resolve=None, evidence_for_day=None, evidence_pins=None,
                   synthetic=False, through=None, next_signal=None):
    """Проверить передачу одного окна. event_day возвращает результат Terra B за одну сессию либо EventDay R28"""
    root = Path(root)
    slot = dict(slot) if isinstance(slot, dict) else {}
    try:
        pins = pinned.manifest()
        days = pinned.bind_slot(root, slot, window, calendar, pins)
        sources, _ = pinned.source_keys(root, pins)
        expected = {}
        for key, source in sources.items():
            if key[0] == window.signal:
                expected.setdefault(key[1], {})[window.model, *key] = source
        previous = dict(zip(days, (window.signal, *days)))
        proof_pins = dict(evidence_pins or {})
        snapshot = deepcopy(snapshot)
        positions = Pretrade(window, snapshot, files, trust)
    except INPUT_ERRORS as error:
        detail = str(error) if isinstance(error, ValueError) else "unavailable_slot_or_source_input"
        issue = assembly.issue(window, window.signal, "STOP", "condition_input", detail)
        return Consumption("STOP", issues=(issue,), path=slot.get("path", ""), slot=slot.get("slot", ""))
    adapter = EventAdapter(root, slot, window, expected, proof_pins, evidence_for_day, resolve,
                           synthetic is True, positions.at)

    def feed(day):
        try:
            value = event_day(day)
        except Exception:
            value = None
        return adapter.adapt(day, previous[day], value)

    result = assembly.assemble_window(window, calendar, snapshot, files, trust, quote=quote, event_day=feed,
                                      origin_tape=origin_tape, origin_sha256=origin_sha256,
                                      through=through, next_signal=next_signal)
    last = result.last_valuation.date if result.last_valuation else ""
    conditions = tuple(dict(row, applied=(row["action_status"] == "CONDITIONAL" and row["date"] <= last))
                       for row in adapter.log)
    status = "STOP" if adapter.failures else result.status
    if status == "PASS" and any(row["applied"] for row in conditions):
        status = "CONDITIONAL"
    if status == "STOP":
        return Consumption(status, daily=result.daily, issues=(*result.issues, *adapter.failures),
                           path=slot["path"], slot=slot["slot"], conditions=conditions)
    return Consumption(status, result.daily, result.checkpoint, result.checkpoint_sha256, result.handoff,
                       result.issues, slot["path"], slot["slot"], conditions)
