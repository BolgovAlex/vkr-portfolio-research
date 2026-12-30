"""Переход позиции и открытых требований по одному событию."""

from copy import deepcopy
from datetime import date
from fractions import Fraction


STAGES = ("BEFORE", "UNORDERED", "AFTER")
KINDS = ("CONVERSION", "VENUE")
SERIES = ("GAP", "TERMS")


def _decision(action, reason):
    return {"action": action, "free_delta": 0, "reason": reason}


def _event_id(row):
    if not isinstance(row, dict):
        raise ValueError("STOP требуется строка terms")
    key = row.get("event_id")
    if not isinstance(key, str) or not key:
        raise ValueError("STOP отсутствует event_id")
    return key


def _quantity(value):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("STOP остаток должен быть неотрицательным целым числом или None")


def _boundary(stage, eligible):
    if stage not in STAGES or (eligible is not None and type(eligible) is not bool):
        raise ValueError("STOP неизвестная стадия или допустимость права")


def transition(row, quantity, stage, eligible, seen):
    """Определить действие со старой бумагой по одной применимой ветви."""
    event = _event_id(row)
    if not isinstance(seen, (set, frozenset)):
        raise ValueError("STOP seen должен быть множеством событий")
    if event in seen:
        return _decision("ALREADY", "EVENT_APPLIED")

    _quantity(quantity)
    _boundary(stage, eligible)
    kind = row.get("kind")
    if kind not in KINDS:
        raise ValueError("STOP неизвестный тип события")
    if quantity == 0:
        return _decision("EMPTY", "ZERO_QUANTITY")
    if stage == "BEFORE":
        return _decision("KEEP", "BEFORE_BOUNDARY")
    if stage == "UNORDERED":
        return _decision("PENDING", "UNORDERED")
    if kind == "VENUE":
        return _decision("PENDING", "VENUE_ONLY")
    if quantity is None:
        return _decision("PENDING", "QUANTITY_UNKNOWN")
    if eligible is None:
        return _decision("PENDING", "ELIGIBILITY_UNKNOWN")
    if not eligible:
        return _decision("PENDING", "INELIGIBLE_BRANCH")
    return _decision("REPLACE", "CONFIRMED_CONVERSION")


def _number(row, field):
    raw = row.get(field)
    if not isinstance(raw, str):
        raise ValueError(f"STOP поле {field} должно быть строкой terms")
    if raw == "":
        return None
    try:
        value = Fraction(raw)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"STOP недопустимая ставка {field}") from error
    if value < 0:
        raise ValueError(f"STOP отрицательная ставка {field}")
    return value


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("STOP требуется дата YYYY-MM-DD")
    return value


def _unit(row):
    kind = row.get("kind")
    if kind not in KINDS:
        raise ValueError("STOP неизвестный тип события")
    successor = row.get("successor")
    if not isinstance(successor, str):
        raise ValueError("STOP successor должен быть строкой terms")
    cash, ratio = _number(row, "cash"), _number(row, "ratio")
    if kind == "VENUE" and (cash is not None or ratio is not None):
        raise ValueError("STOP условия обмена в записи VENUE")
    return {"successor": successor or None, "cash_per_share": cash, "ratio": ratio}


def _scaled(rate, quantity):
    if quantity == 0 or rate == 0:
        return Fraction(0)
    if rate is None or quantity is None:
        return None
    return rate * quantity


def _claim(unit, quantity):
    shares = _scaled(unit["ratio"], quantity)
    whole, fraction = (None, None) if shares is None else divmod(shares, 1)
    return {
        "successor": unit["successor"],
        "shares": shares,
        "whole": whole,
        "fraction": fraction,
        "exchange_cash": _scaled(unit["cash_per_share"], quantity),
    }


def branch_rights(row, quantity):
    """Посчитать точные условные требования по обмену, без отдельного дивиденда."""
    _quantity(quantity)
    return _claim(_unit(row), quantity)


def _special_terms(row):
    rate = _number(row, "special")
    record = row.get("record")
    if not isinstance(record, str):
        raise ValueError("STOP record должен быть строкой terms")
    return (_date(record) if record else None), rate


def _state_copy(state):
    fields = {"series", "issue", "old", "free_cash", "rights", "seen"}
    if not isinstance(state, dict) or not fields <= state.keys():
        raise ValueError("STOP неполное состояние позиции")
    series, issue, cash = state["series"], state["issue"], state["free_cash"]
    if series not in SERIES or not isinstance(issue, str) or not issue:
        raise ValueError("STOP неизвестная серия или выпуск счета")
    _quantity(state["old"])
    if cash is not None and type(cash) not in (int, Fraction):
        raise ValueError("STOP касса должна быть точной суммой или None")
    if not isinstance(state["rights"], dict) or not isinstance(state["seen"], (set, frozenset)):
        raise ValueError("STOP требуется реестр прав и множество событий")
    return deepcopy(state)


def _scope(state, row):
    if (row.get("series"), row.get("issue")) != (state["series"], state["issue"]):
        raise ValueError("STOP событие относится к другой серии или выпуску")


def _entry(state, event):
    value = state["rights"].get(event, {})
    if not isinstance(value, dict):
        raise ValueError("STOP неверная запись открытого права")
    return value


def _alternatives(rows, event):
    choices = {}
    anchor = None
    for row in rows:
        identity = (_event_id(row), row.get("series"), row.get("issue"), _date(row.get("effective")), row.get("kind"))
        if anchor is None:
            anchor = identity
        if identity != anchor or identity[0] != event:
            raise ValueError("STOP ветви относятся к разным событиям")
        branch = row.get("branch")
        if not isinstance(branch, str) or not branch or branch in choices:
            raise ValueError("STOP пустая или дублированная ветвь")
        choices[branch] = _unit(row)
    return choices


def apply_event(state, rows, *, stage, eligible, branch=None):
    """Применить обмен один раз или сохранить условные варианты до подтверждения."""
    try:
        original = tuple(rows)
    except TypeError as error:
        raise ValueError("STOP требуется набор ветвей") from error
    if not original:
        raise ValueError("STOP отсутствуют ветви")
    row = original[0]
    event = _event_id(row)
    updated = _state_copy(state)
    decision = transition(row, updated["old"], stage, eligible, updated["seen"])
    current = _entry(updated, event)
    if decision["action"] == "ALREADY":
        earlier = current.get("exchange")
        if branch is not None and isinstance(earlier, dict) and branch != earlier.get("branch"):
            decision = _decision("ALREADY", "LATE_BRANCH_CONFLICT")
        return {**decision, "state": updated}

    _scope(updated, row)
    if decision["action"] in ("KEEP", "EMPTY") or stage != "AFTER" or row["kind"] == "VENUE":
        return {**decision, "state": updated}
    if "exchange" in current:
        raise ValueError("STOP открытый обмен отсутствует в seen")

    packet = _alternatives(original, event)
    options = dict(current.get("alternatives", {}))
    for name, unit in packet.items():
        if name in options and unit != options[name]:
            raise ValueError("STOP противоречивое свидетельство по сохраненной ветви")
        options[name] = unit
    if branch is not None and (not isinstance(branch, str) or branch not in options):
        raise ValueError("STOP выбор владельца отсутствует в наборе ветвей")
    if branch is None and options.keys() == {"ordinary"}:
        branch = "ordinary"

    current["alternatives"] = options
    updated["rights"][event] = current
    if decision["action"] == "REPLACE":
        if branch is None:
            decision = _decision("PENDING", "ELECTION_UNKNOWN")
        else:
            quantity = updated["old"]
            current["exchange"] = {"branch": branch, "old_quantity": quantity, **_claim(options[branch], quantity)}
            updated["old"] = 0
            updated["seen"] = updated["seen"] | {event}
    return {**decision, "state": updated}


def apply_special(state, row, record_quantity, *, stage, eligible):
    """Записать особое право на отдельной границе в том же событии."""
    event = _event_id(row)
    updated = _state_copy(state)
    current = _entry(updated, event)
    if "special" in current:
        return {**_decision("ALREADY", "SPECIAL_APPLIED"), "state": updated}

    _scope(updated, row)
    _quantity(record_quantity)
    _boundary(stage, eligible)
    if stage == "BEFORE":
        return {**_decision("KEEP", "BEFORE_RECORD"), "state": updated}
    record, rate = _special_terms(row)
    if record is None and rate is None:
        decision = _decision("KEEP", "NO_SEPARATE_RIGHT")
    elif record_quantity == 0 or rate == 0:
        decision = _decision("EMPTY", "ZERO_RECORD_RIGHT")
    elif stage != "AFTER" or record_quantity is None or eligible is not True or record is None:
        decision = _decision("PENDING", "RECORD_RIGHT_UNCONFIRMED")
    else:
        current["special"] = {"record": record, "record_quantity": record_quantity, "cash": _scaled(rate, record_quantity)}
        updated["rights"][event] = current
        decision = _decision("ACCRUE", "CONFIRMED_RECORD_RIGHT")
    return {**decision, "state": updated}
