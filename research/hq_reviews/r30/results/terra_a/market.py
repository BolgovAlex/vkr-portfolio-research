"""Проверенная передача пакета R30 к котировке одной сессии R29"""

import csv
import hashlib
import io
import json
import re
import types
from pathlib import Path


DOCUMENT_FIELDS = frozenset(("slot", "decision_sha256", "orders_sha256", "packets_sha256",
                             "holdings_sha256", "packet_commitment", "holdings_commitment"))
ORDER_FIELDS = ("model", "signal", "execution", "security_id", "held_at_signal",
                "signed_order", "signal_mark_usd", "order_limit_usd")
PACKET_FIELDS = ("model", "signal", "execution", "order_count", "orders_sha256")
HOLDING_FIELDS = ("model", "signal", "security_id", "held_shares")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")
NATURAL = re.compile(r"(?:0|[1-9][0-9]*)\Z")
ENGINE_PATH = "research/hq_reviews/r26/results/terra_a/engine.py"
ENGINE_SHA256 = "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b"


class Stop(ValueError):
    """Остановка с известным ключом и действием"""

    def __init__(self, reason, *, key=None, action="prepare"):
        super().__init__(reason)
        self.reason = reason
        self.key = dict(key or {})
        self.action = action


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _checked(raw, expected, label, key):
    if not isinstance(raw, bytes) or not isinstance(expected, str) or not HEX256.fullmatch(expected):
        raise Stop(label + ": bytes or independent SHA missing", key=key, action="verify_" + label)
    if _sha(raw) != expected:
        raise Stop(label + ": SHA mismatch", key=key, action="verify_" + label)


def _table(raw, fields, label, key):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != fields:
            raise Stop(label + ": invalid header", key=key, action="verify_" + label)
        rows = list(reader)
        if any(None in row or any(not isinstance(value, str) for value in row.values()) for row in rows):
            raise Stop(label + ": malformed row", key=key, action="verify_" + label)
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": malformed CSV", key=key, action="verify_" + label) from error


def _commit(values):
    raw = json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return _sha(raw)


def _document(submission, expected_sha, slot, decision_sha):
    key = {name: slot[name] for name in ("path", "model", "signal", "execution") if name in slot}
    _checked(submission, expected_sha, "submission", key)
    if not isinstance(decision_sha, str) or not HEX256.fullmatch(decision_sha):
        raise Stop("independent decision SHA missing", key=key, action="verify_decision")
    try:
        document = json.loads(submission.decode("utf-8"))
        canonical = json.dumps(document, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError, TypeError) as error:
        raise Stop("submission: invalid JSON", key=key, action="verify_submission") from error
    if not isinstance(document, dict) or set(document) != DOCUMENT_FIELDS or canonical != submission:
        raise Stop("submission: noncanonical document or fields", key=key, action="verify_submission")
    if document["slot"] != slot:
        raise Stop("submission slot differs from independent slot", key=key, action="verify_slot")
    if document["decision_sha256"] != decision_sha:
        raise Stop("submission decision differs from independent SHA", key=key, action="verify_decision")
    for name in DOCUMENT_FIELDS - {"slot"}:
        if not isinstance(document[name], str) or not HEX256.fullmatch(document[name]):
            raise Stop("submission: invalid " + name, key=key, action="verify_submission")
    return document, key


def _holdings_and_orders(slot, holdings, orders, packets, key):
    holding_rows = _table(holdings, HOLDING_FIELDS, "holdings", key)
    order_rows = _table(orders, ORDER_FIELDS, "orders", key)
    packet_rows = _table(packets, PACKET_FIELDS, "packets", key)
    ids = []
    index = {}
    for row in holding_rows:
        security_id = row["security_id"]
        if (row["model"] != slot["model"] or row["signal"] != slot["signal"]
                or not security_id or security_id.strip() != security_id or security_id in index
                or (row["held_shares"] and not NATURAL.fullmatch(row["held_shares"]))):
            raise Stop("invalid holding key, quantity or duplicate", key=dict(key, security_id=security_id),
                       action="verify_holdings")
        index[security_id] = row
        ids.append(security_id)
    if ids != sorted(ids):
        raise Stop("holdings must be sorted by security_id", key=key, action="verify_holdings")
    seen = set()
    for row in order_rows:
        security_id = row["security_id"]
        if (tuple(row[name] for name in ("model", "signal", "execution")) !=
                (slot["model"], slot["signal"], slot["execution"])
                or not security_id or security_id.strip() != security_id or security_id in seen):
            raise Stop("invalid or duplicate order key", key=dict(key, security_id=security_id),
                       action="verify_orders")
        seen.add(security_id)
        if security_id not in index:
            raise Stop("order security absent from holdings", key=dict(key, security_id=security_id),
                       action="verify_holdings")
    if len(packet_rows) != 1 or tuple(packet_rows[0][name] for name in ("model", "signal", "execution")) != (
            slot["model"], slot["signal"], slot["execution"]):
        raise Stop("exactly one matching packet required", key=key, action="verify_packets")
    return order_rows, index


def _engine(key):
    root = Path(__file__).resolve().parents[5]
    try:
        raw = (root / ENGINE_PATH).read_bytes()
    except OSError as error:
        raise Stop("R26 engine unavailable", key=key, action="verify_engine") from error
    _checked(raw, ENGINE_SHA256, "engine", key)
    module = types.ModuleType("r30_pinned_r26_terra_a_engine")
    exec(compile(raw, ENGINE_PATH, "exec"), module.__dict__)
    return module


def _precheck(reader, engine, slot, orders, holdings, key):
    for row in orders:
        security_id = row["security_id"]
        item_key = dict(key, security_id=security_id)
        mark = reader.mark(dict(slot), security_id)
        expected = {name: slot[name] for name in ("path", "model", "signal", "execution")}
        expected.update(security_id=security_id, authorization="NOT_GRANTED")
        if (not isinstance(mark, dict) or any(mark.get(name) != value for name, value in expected.items())
                or mark.get("status") not in ("CONDITIONAL", "UNKNOWN")):
            raise Stop("signal mark context differs", key=item_key, action="verify_signal_mark")
        position = dict(holdings[security_id], mark_usd=mark.get("mark_usd", ""))
        try:
            outcome = engine.execute_order(row, position, mark, slot["execution"], None,
                                           inventory_complete=True, mark_verified=False)
        except engine.Stop as error:
            raise Stop(str(error), key=item_key, action="verify_known_order") from error
        if outcome.get("status") != "UNKNOWN":
            raise Stop("order precheck unexpectedly obtained execution", key=item_key, action="verify_known_order")


class Session:
    """Только выбранная дата и уже проверенный состав одного пакета"""

    __slots__ = ("_day", "_holdings", "_holdings_sha", "_holdings_commitment", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("session is immutable", action="verify_session")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("session is immutable", action="verify_session")
        object.__delattr__(self, name)

    def __init__(self, day, holdings, holdings_sha, holdings_commitment):
        self._day = day
        self._holdings = holdings
        self._holdings_sha = holdings_sha
        self._holdings_commitment = holdings_commitment
        self._sealed = True

    def quote(self, security_id):
        return self._day.quote(security_id)

    def fills(self):
        return self._day.fills(self._holdings, self._holdings_sha, self._holdings_commitment)


def prepare(reader, slot, decision_sha256, submission, submission_sha256, orders, packets, holdings):
    """Проверить подачу и вернуть вызов одной даты без открытия будущих цен"""
    if not isinstance(slot, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in slot.items()):
        raise Stop("independent slot must be a string dictionary", action="verify_slot")
    slot = dict(slot)
    if not {"path", "model", "signal", "execution"}.issubset(slot):
        raise Stop("independent slot key missing", key=slot, action="verify_slot")
    document, key = _document(submission, submission_sha256, slot, decision_sha256)
    for raw, field, label in ((orders, "orders_sha256", "orders"), (packets, "packets_sha256", "packets"),
                              (holdings, "holdings_sha256", "holdings")):
        _checked(raw, document[field], label, key)
    try:
        packet_commitment = _commit([slot["path"], slot["model"], slot["signal"], slot["execution"],
                                     document["orders_sha256"], document["packets_sha256"]])
        holdings_commitment = _commit([slot["path"], slot["model"], slot["signal"], "1", document["holdings_sha256"]])
    except UnicodeError as error:
        raise Stop("invalid commitment fields", key=key, action="verify_commitment") from error
    if document["packet_commitment"] != packet_commitment:
        raise Stop("packet commitment differs", key=key, action="verify_packet_commitment")
    if document["holdings_commitment"] != holdings_commitment:
        raise Stop("holdings commitment differs", key=key, action="verify_holdings_commitment")
    order_rows, holding_index = _holdings_and_orders(slot, holdings, orders, packets, key)
    engine = _engine(key)
    prepared = reader.prepare(slot, orders, document["orders_sha256"], packets, document["packets_sha256"],
                              document["packet_commitment"])
    _precheck(reader, engine, slot, order_rows, holding_index, key)

    def open_day(date):
        day = reader.open_day(prepared, date)
        return Session(day, holdings, document["holdings_sha256"], document["holdings_commitment"])

    return open_day
