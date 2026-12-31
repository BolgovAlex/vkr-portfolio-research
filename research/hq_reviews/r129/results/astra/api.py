"""Причинная проверка трех вспомогательных полей на одном сигнале R129"""

from fractions import Fraction
from hashlib import sha256
from math import isfinite
from statistics import median

from r129 import feed


AUX = feed.FIELDS[8:]
VOL = "volatility_21_annualized"
MIN_DONORS = 10
MIN_PAIRS = 100


def initial():
    """В состоянии нет меток, значений признаков или календаря масок"""
    return {"last": None, "errors": {
        field: {"n": 0, "group": Fraction(), "overall": Fraction()} for field in AUX
    }}


def _validate(signal, state):
    if not isinstance(signal, dict) or signal.get("day") not in feed.DAYS:
        raise ValueError("signal.day - требуется дата решения R129")
    day = signal["day"]
    if not isinstance(state, dict) or set(state) != {"last", "errors"}:
        raise ValueError(f"{day} - структура состояния")
    last = state["last"]
    if last is not None and (last not in feed.DAYS or last >= day):
        raise ValueError(f"{day} - требуется строго прошлое состояние")
    errors = state["errors"]
    if not isinstance(errors, dict) or set(errors) != set(AUX):
        raise ValueError(f"{day} - ключи истории")
    for field, row in errors.items():
        if (not isinstance(row, dict) or set(row) != {"n", "group", "overall"}
                or type(row["n"]) is not int or row["n"] < 0
                or any(type(row[k]) not in (int, Fraction) or row[k] < 0
                       for k in ("group", "overall"))
                or (last is None and row["n"])
                or (not row["n"] and (row["group"] or row["overall"]))):
            raise ValueError(f"{day} - история {field}")
    members = signal.get("members")
    if not isinstance(members, dict):
        raise ValueError(f"{day} - состав")
    for key, row in members.items():
        if not isinstance(key, str) or not key.strip() or not isinstance(row, dict):
            raise ValueError(f"{day} - метка или строка")
        if any(k not in row or (row[k] is not None and
               (not isinstance(row[k], str) or not row[k].strip())) for k in ("permno", "cusip")):
            raise ValueError(f"{day} {key} - кандидаты ключа")
        values = row.get("values")
        if not isinstance(values, dict) or values.keys() != set(feed.FIELDS):
            raise ValueError(f"{day} {key} - ожидаются 11 полей")
        for field, x in values.items():
            if x is not None and (type(x) not in (float, int) or not isfinite(x)):
                raise ValueError(f"{day} {key} - {field}")


def _groups(members):
    order = sorted((k for k, row in members.items() if feed.eligible(row, 8)),
                   key=lambda k: (members[k]["values"][VOL], k))
    return {key: 5 * i // len(order) for i, key in enumerate(order)}


def _gate(history):
    if history["n"] < MIN_PAIRS:
        return "SHORT_HISTORY"
    return "ALLOW" if history["group"] <= history["overall"] else "HIGH_ERROR"


def _median(donors):
    return median(donors) if len(donors) >= MIN_DONORS else None


def _hidden(day, key, field):
    return sha256(f"{day}|{key}|{field}".encode("utf-8")).digest()[0] < 51


def _audit(day, field, observed, groups):
    # Все скрытые значения исключаются до вычисления обеих медиан
    hidden = []
    donors = [[] for _ in range(5)]
    for key, value in observed.items():
        if _hidden(day, key, field):
            hidden.append((groups[key], value))
        else:
            donors[groups[key]].append(value)
    common = _median([x for block in donors for x in block])
    local = [_median(block) for block in donors]
    err = {"n": 0, "group": Fraction(), "overall": Fraction()}
    if common is not None:
        for i, x in hidden:
            prediction = local[i]
            if prediction is not None:
                err["n"] += 1
                err["group"] += abs(x - prediction)
                err["overall"] += abs(x - common)
    return len(hidden), err


def inspect_step(signal, state) -> tuple[dict, dict, dict]:
    """Тот же переход с дополнительными счетчиками для отчета вне состояния"""
    _validate(signal, state)
    day, members = signal["day"], signal["members"]
    groups = _groups(members)
    past = state["errors"]
    gates = {field: _gate(past[field]) for field in AUX}
    out = {}
    for key, row in members.items():
        ready = feed.eligible(row, 11)
        if key in groups:
            reason = "FULL" if ready else ""
        elif row["permno"] is None and row["cusip"] is None:
            reason = "NO_KEY"
        else:
            reason = "MISSING_CORE"
        out[key] = {"values": dict(row["values"]), "ready": ready, "filled": [], "reason": reason}

    observed = {}
    stats = {}
    for field in AUX:
        # Реальный пропуск получает всех известных доноров своей группы до маски
        known = {k: Fraction(str(x)) for k in groups
                 if (x := members[k]["values"][field]) is not None}
        observed[field] = known
        donors = [[] for _ in range(5)]
        for key, value in known.items():
            donors[groups[key]].append(value)
        medians = [_median(block) for block in donors]
        gate = gates[field]
        counts = {"gate": gate, "known": len(known), "missing": len(groups) - len(known),
                  "enough": 0, "allowed": 0, "filled": 0}
        for key, i in groups.items():
            if key in known:
                continue
            value = medians[i]
            counts["enough"] += int(value is not None)
            counts["allowed"] += int(gate == "ALLOW")
            row = out[key]
            if gate == "ALLOW" and value is not None:
                row["values"][field] = float(value)
                row["filled"].append(field)
                counts["filled"] += 1
            else:
                cause = "FEW_DONORS" if gate == "ALLOW" else gate
                row["reason"] += f"|{field}:{cause}"
        stats[field] = counts
    for key in groups:
        row = out[key]
        if not row["reason"]:
            row.update(ready=True, reason="FILLED")
        else:
            row["reason"] = row["reason"].lstrip("|")

    # Ошибки сегодняшних масок попадут в допуск только при следующем вызове
    errors = {}
    for field in AUX:
        hidden, delta = _audit(day, field, observed[field], groups)
        stats[field].update(hidden=hidden, **delta)
        errors[field] = {k: past[field][k] + x for k, x in delta.items()}
    return out, {"last": day, "errors": errors}, stats


def step(signal, state) -> tuple[dict, dict]:
    """Результат по всем исходным меткам и новое состояние без изменения аргументов"""
    result, next_state, _ = inspect_step(signal, state)
    return result, next_state
