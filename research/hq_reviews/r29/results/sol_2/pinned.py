"""Опубликованное расписание и исходные ключи событий"""

import csv
from hashlib import sha256
import io
import json
from pathlib import Path


HQ = Path("research/hq_reviews")
R29 = HQ / "r29"
REVISION = "f0e581bc16ef5397973c573795cfd979b8608d1e"
SLOTS = R29 / "inputs/slots.csv"
CONDITIONS = R29 / "inputs/conditions.csv"
DEPENDENCIES = R29 / "inputs/dependencies.csv"
GATES = HQ / "r28/results/terra_b/output/gates.csv"
SESSIONS = HQ / "r25/inputs/sessions.csv"
BASE_KEY = ("signal", "date", "security_id")
SOURCE_KEY = (*BASE_KEY, "event_type", "origin")


def manifest():
    spec = json.loads(Path(__file__).with_name("input_pins.json").read_bytes())
    if spec["assignment_commit"] != REVISION or spec["role"] != "sol_2":
        raise ValueError("input_manifest_context")
    return spec["files"]


def read(root, path, pins):
    raw = (root / path).read_bytes()
    if sha256(raw).hexdigest() != pins[str(path)]["sha256"]:
        raise ValueError(f"input_hash_mismatch: {path}")
    return raw


def table(root, path, pins):
    return list(csv.DictReader(io.StringIO(read(root, path, pins).decode("utf-8"), newline=""), strict=True))


def unique(rows, key):
    indexed = {tuple(row[name] for name in key): row for row in rows}
    if len(indexed) != len(rows):
        raise ValueError("duplicate_source_key")
    return indexed


def bind_slot(root, slot, window, calendar, pins):
    slots = unique(table(root, SLOTS, pins), ("slot",))
    if len(slots) != 72 or slots.get((slot["slot"],)) != slot or slot["authorization"] != "NOT_GRANTED":
        raise ValueError("slot_not_pinned")
    if (slot["model"], slot["signal"], slot["execution"], slot["end"]) != (
        window.model, window.signal, window.execution, window.boundary,
    ):
        raise ValueError("slot_window_mismatch")
    expected = tuple(row["date"] for row in table(root, SESSIONS, pins) if row["signal"] == window.signal)
    supplied = tuple(day for day in calendar.sessions if window.signal < day <= window.boundary)
    if supplied != expected or len(expected) != int(slot["sessions"]):
        raise ValueError("slot_session_mismatch")
    return expected


def source_keys(root, pins):
    """Сверить флаги трех таблиц до приема результата Terra B"""
    cash = unique(table(root, CONDITIONS, pins), SOURCE_KEY)
    flags = unique(table(root, GATES, pins), SOURCE_KEY)
    gaps = unique(table(root, DEPENDENCIES, pins), BASE_KEY)
    cash_keys = {key for key in flags if key[3] == "dividends"}
    basis = set(flags) - cash_keys
    if not (cash.keys() == cash_keys and len(cash) == 13 and len(gaps) == 43 and len(basis) == 1
            and all(row["price"] == "UNKNOWN" and row["authorization"] == "NONE" for row in gaps.values())
            and {key[:3] for key in flags} == {key for key, row in gaps.items() if row["event"] == "STOP"}
            and all(row["source_status"] == "STOP" for row in (*cash.values(), *flags.values()))
            and all(cash[key]["proof_sha256"] == flags[key]["proof_sha256"] for key in cash)
            and all(gaps[key[:3]]["issue"] == "BASIS" and flags[key]["symbol"] == "PFE" for key in basis)):
        raise ValueError("source_key_inventory_mismatch")
    return flags, gaps
