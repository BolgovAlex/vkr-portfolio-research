"""Последовательная сверка журнала с отдельной описью. Не дает разрешения на запуск"""
import json
import re

from .contract import Calendar, Refusal, coordinator, digest, encode, identity, require
from .proof import CASES, FIELDS


class JournalRefusal(Refusal):
    def __init__(self, key, reason, status, accepted, last, action):
        self.accepted, self.last_accepted, self.action = accepted, last, action
        super().__init__(key, reason, status)


def _document(body, pin, name):
    require(body is not None and pin, name, "missing external pin", "UNKNOWN")
    require(type(body) is bytes and digest(body) == pin, name, "external SHA-256")
    obj = json.loads(body)
    require(type(obj) is dict and encode(obj) == body, name, "noncanonical document")
    return obj


def _hash(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def _inputs(begin, slot, forecast, previous, remaining, catalog):
    key = identity(slot)
    require(set(begin) == {"event", "slot", "mode", "inputs", "previous_sha256", "remaining"}
            and begin["event"] == "BEGIN" and begin["mode"] == "OWN", key, "expected BEGIN")
    require(begin["slot"] == slot, key, "slot order, path or repeat")
    require(begin["previous_sha256"] == previous, key, "wrong previous receipt")
    require(encode(begin["remaining"]) == encode(remaining), key, "remaining budget")
    data = begin["inputs"]
    require(set(data) == {*FIELDS, "hashes", "matrices"} and all(_hash(data[k]) for k in FIELDS),
            key, "input commitments")
    hashes = data["hashes"]
    require(set(hashes) == coordinator.adapter.FILES and all(_hash(v) for v in hashes.values())
            and hashes["forecast.json"] == slot["forecast_sha256"], key, "input hashes")
    require(data["matrices"] == {m: forecast[m+"_sha256"] for m in ("separate", "once")}, key, "matrices")
    inventory = coordinator.intake.encode(dict(model=slot["model"], signal=slot["signal"],
                                                complete=True, hashes=hashes))
    require(data["ledger_sha256"] == data["bound_sha256"] == digest(inventory), key, "OWN inventory")
    lock = json.loads(catalog.forecast(slot["model"], slot["signal"]).lock)
    lock["hashes"] = hashes
    require(digest(coordinator.intake.encode(lock)) == data["packet_lock_sha256"], key, "packet description")


def _end(end, begin, key):
    require(set(end) == {"event", "begin_sha256", "status", "reason", "exit_code", "cases",
                         "evidence_sha256", "targets_sha256"} and end["event"] == "END", key, "expected END")
    require(end["begin_sha256"] == digest(encode(begin)), key, "wrong BEGIN binding")
    require(type(end["exit_code"]) is int and end["status"] in ("PASS", "STOP", "UNKNOWN")
            and type(end["reason"]) is str, key, "exit record")
    if end["status"] != "PASS":
        raise Refusal(key, end["reason"] or "decision refused", end["status"])
    require(end["exit_code"] == 0 and not end["reason"], key, "exit code or error")
    require(end["cases"] == CASES, key, "four single searches")
    require(all(_hash(end[k]) for k in ("evidence_sha256", "targets_sha256")), key, "output hashes")


def verify_journal(root, document, journal_sha256, *, expected, expected_sha256):
    """Проверить полную попытку либо остановиться на первом отказе с длиной префикса"""
    accepted, last, key, action = 0, None, (), "HEADER"
    try:
        log = _document(document, journal_sha256, "journal")
        pins = _document(expected, expected_sha256, "manifest")
        require(set(log) == {"scope", "attempt_sha256", "environment", "events"}
                and set(pins) == {"scope", "attempt_sha256", "commitments"}, key, "schema")
        require(log["scope"] == pins["scope"] and log["scope"] in ("SYNTHETIC", "OWN")
                and _hash(log["attempt_sha256"]) and log["attempt_sha256"] == pins["attempt_sha256"],
                key, "attempt or scope")
        require(log["environment"] == coordinator.environment(root), key, "runtime or threads")
        events, commitments = log["events"], pins["commitments"]
        require(type(events) is list and type(commitments) is list, key, "entries")
        calendar = Calendar(root)
        catalog = coordinator.intake.Catalog(root)
        remaining = dict(decisions=72, kelly=192, markowitz=96)
        prior = {}
        for i, slot in enumerate(calendar.slots):
            action, key = "BEGIN", identity(slot)
            forecast = calendar.check(slot)
            book = slot["path"], slot["model"]
            require(2*i < len(events), key, "missing BEGIN", "UNKNOWN")
            begin = events[2*i]
            _inputs(begin, slot, forecast, prior.get(book), remaining, catalog)
            require(i < len(commitments), key, "missing commitment", "UNKNOWN")
            pin = commitments[i]
            require(set(pin) == {"begin_sha256", "end_sha256"} and pin["begin_sha256"] == digest(encode(begin)),
                    key, "independent input commitment")
            engine = "markowitz" if slot["model"] == "M" else "kelly"
            require(remaining["decisions"] > 0 and remaining[engine] >= 4, key, "exhausted budget")
            action = "END"
            require(2*i+1 < len(events), key, "missing END", "UNKNOWN")
            end = events[2*i+1]
            _end(end, begin, key)
            require(pin["end_sha256"] == digest(encode(end)), key, "independent output commitment")
            prior[book] = pin["end_sha256"]
            remaining["decisions"] -= 1
            remaining[engine] -= 4
            accepted, last = i+1, key
        action = "FINISH"
        require(len(events) == 2*accepted and len(commitments) == accepted and not any(remaining.values()),
                key, "extra attempt or entry")
        return dict(structure="PASS", scope=log["scope"], accepted=accepted, last_accepted=last,
                    remaining=remaining, authorization="NOT_GRANTED")
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
        reason = exc.strerror if isinstance(exc, OSError) else getattr(exc, "reason", str(exc))
        raise JournalRefusal(key, reason, getattr(exc, "status", "STOP"), accepted, last, action) from exc
