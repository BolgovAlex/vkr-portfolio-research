"""Состояние и целые лоты из R21"""

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction as F
from hashlib import sha256
import json
from math import floor
import struct

from .certificate import SIGNS

STATE = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
HOLDINGS = ("model", "signal", "security_id", "held_shares", "mark_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "mark_usd")
TARGETS = ("model", "signal", "security_id", "rule_status", "target_shares")
INTERPOLATIONS = ("separate", "once")
REPRESENTATIONS = ("exact", "binary64")
CASES = tuple(f"{a}/{b}" for a in INTERPOLATIONS for b in REPRESENTATIONS)
LABELS = {*SIGNS, "hold", "zero"}


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        self.issue = {"status": status, "key": key, "reason": reason}
        super().__init__(f"{status} {key}: {reason}")


@dataclass(frozen=True)
class Account:
    signal: str
    nav: F
    active: tuple
    held: dict
    marks: dict

    @property
    def key(self):
        return "M", self.signal


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(status, key, reason)


def table(path, fields, optional=()):
    rows = []
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            header = reader.fieldnames or []
            require(len(header) == len(set(header)) and set(fields) <= set(header) <= set(fields + optional),
                    (path.name,), "неверный заголовок")
            for row in reader:
                context = tuple(row.get(k, "") for k in ("model", "signal", "security_id") if k in header)
                require(None not in row and None not in row.values(), context or (path.name,),
                        f"{path.name}, строка {reader.line_num}: число полей")
                rows.append(row)
    except (OSError, UnicodeError, csv.Error) as err:
        raise Refusal("STOP", (path.name,), str(err)) from None
    return rows


def json_document(path, key, missing_status="STOP"):
    def unique_fields(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), key, f"{path.name}: повтор поля JSON")
        return result

    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    except FileNotFoundError:
        raise Refusal(missing_status, key, f"отсутствует {path.name}") from None
    except (OSError, UnicodeError, json.JSONDecodeError) as err:
        raise Refusal("STOP", key, f"{path.name}: {err}") from None


def number(value, key, field):
    try:
        return F(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise Refusal("STOP", key, f"{field} требует точное число") from None


def issue_id(row, seen, key, name):
    sid = row["security_id"]
    require(sid and sid == sid.strip(), (*key, sid), f"{name}: неверный выпуск")
    require(sid not in seen, (*key, sid), f"{name}: повтор ключа")
    return sid


def parse_account(states, holdings, quotes):
    require(len(states) == 1, ("state.csv",), "нужно одно состояние")
    state = states[0]
    signal = state["signal"]
    key = "M", signal
    require(state["model"] == "M", (state["model"], signal), "ожидается книга M")
    try:
        timestamp = datetime.fromisoformat(signal + "T23:00:00+00:00")
    except ValueError:
        raise Refusal("STOP", key, "нужна дата сигнала ISO") from None
    require(timestamp.date().isoformat() == signal, key, "нужна дата сигнала ISO")
    nav = number(state["nav_usd"], key, "nav_usd")
    amounts = [number(state[field], key, field) for field in STATE[3:]]
    require(nav > 0 and min(amounts) >= 0, key, "нужны положительный NAV и неотрицательные остатки")

    all_marks, active = {}, []
    for row in quotes:
        sid = issue_id(row, all_marks, key, "marks.csv")
        k = *key, sid
        try:
            stamp = datetime.fromisoformat(row["signal_at_utc"].replace("Z", "+00:00"))
        except ValueError:
            raise Refusal("STOP", k, "неверное время сигнальной отметки") from None
        require(row["signal"] == signal and stamp == timestamp and stamp.utcoffset() == timezone.utc.utcoffset(None),
                k, "отметка должна принадлежать времени этого сигнала UTC")
        mark = number(row["mark_usd"], k, "mark_usd")
        require(mark > 0 and row["active"] in ("0", "1"), k, "неверная отметка или active")
        all_marks[sid] = mark
        if row["active"] == "1":
            active.append(sid)
    active_ids = set(active)
    require(len(active_ids) == 16, key, "ожидаются 16 активных выпусков")

    held, marks = {}, {}
    for row in holdings:
        sid = issue_id(row, held, key, "holdings.csv")
        k = *key, sid
        require((row["model"], row["signal"]) == key, k, "позиция другой книги или даты")
        quantity = number(row["held_shares"], k, "held_shares")
        mark = number(row["mark_usd"], k, "mark_usd")
        require(quantity.denominator == 1 and quantity >= 0, k, "позиция должна быть целой неотрицательной")
        require(sid in all_marks and mark == all_marks[sid], k, "нет согласованной сигнальной отметки")
        require(sid in active_ids or quantity > 0, k, "неактивный выпуск должен быть положительным выходом")
        held[sid] = quantity.numerator
        marks[sid] = mark
    for sid in active:
        require(sid in held, (*key, sid), "пропущена активная позиция")
    require(all_marks.keys() == held.keys(), key, "отметки и позиции не образуют один состав")
    calculated = sum(amounts) + sum(held[sid] * marks[sid] for sid in held)
    require(nav == calculated, key, f"NAV {nav} не совпадает с учетом {calculated}")
    return Account(signal, nav, tuple(active), held, marks)


def load_account(source):
    return parse_account(table(source / "state.csv", STATE), table(source / "holdings.csv", HOLDINGS),
                         table(source / "marks.csv", MARKS))


def exact_current(account):
    return {sid: shares * account.marks[sid] / account.nav for sid, shares in account.held.items()}


def matrix_hash(matrix):
    binary = b"".join(struct.pack(f"<{len(row)}d", *row) for row in matrix)
    return sha256(binary).hexdigest()


def certified_target(details, account, sid):
    held, mark, nav = account.held[sid], account.marks[sid], account.nav
    quantities = {case: floor(proof["weight"] * nav / mark) for case, proof in details.items()}
    u = held * mark / nav
    strict = all(proof["classification"] == "hold_interior" and proof["hold_slack"] > 0
                 for proof in details.values())
    if held > 0 and strict and all(details[case]["weight"] == u for case in ("separate/exact", "once/exact")):
        return "HOLD", held, quantities
    if len(set(quantities.values())) == 1:
        return "CELL", quantities[CASES[0]], quantities
    return "UNKNOWN", None, quantities
