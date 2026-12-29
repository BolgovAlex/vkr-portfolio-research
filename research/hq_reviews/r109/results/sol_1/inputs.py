"""Чтение полей, нужных для сравнения опубликованных состояний."""

import csv
import gzip

from limits import GATES, PHASES, PREVIOUS_PHASES, measure_phases


MODELS = ("H", "B", "M")
BUDGETS = ("0", "1", "2", "ALL")
STEPS = range(600)


def csv_rows(path, required, compressed=False):
    opener = gzip.open if compressed else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if not required <= set(reader.fieldnames or ()):
            raise ValueError(f"UNKNOWN: обязательные поля {path.name} отсутствуют")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError(f"STOP: повтор имени поля в {path.name}")
        yield from reader


def integer(row, field, optional=False):
    value = row[field]
    if value in ("", None):
        if optional:
            return None
        raise ValueError(f"UNKNOWN: отсутствует {field}")
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(f"STOP: неверное целое значение {field}") from error


def read_ledger(path, previous=False):
    names = PREVIOUS_PHASES if previous else PHASES
    quantities = ("nav", "opening", "fee", "slippage", "earned", "revaluation", "nav_after", "cash", "claims")
    slacks = tuple(phase + cap for phase in names for cap in ("80", "10"))
    maybe = ("required", "confirmed", "guarantee80", "guarantee10")
    identity = ("model", "step", "mode") if previous else ("model", "step", "budget", "action", "gate", *maybe)
    budgets = ("PREVIOUS",) if previous else BUDGETS
    expected = {(model, budget, step) for model in MODELS for budget in budgets for step in STEPS}
    ledger = {}
    for raw in csv_rows(path, set(identity + quantities + slacks)):
        model, step = raw["model"], integer(raw, "step")
        budget = "PREVIOUS" if previous else raw["budget"]
        key = (model, budget, step)
        if key in ledger or key not in expected or (previous and raw["mode"] != "NEXT"):
            raise ValueError(f"STOP: неверный или повторный шаг {key}")
        row = dict(model=model, budget=budget, step=step,
                   **{field: integer(raw, field) for field in quantities + slacks})
        if not previous:
            row.update(action=raw["action"], gate=raw["gate"], **{n: integer(raw, n, True) for n in maybe})
            if row["gate"] not in GATES or row["action"] not in ("FULL", "CUT", "STOP"):
                raise ValueError(f"STOP: неверный статус {key}")
            unguided = row["gate"] == "NO_GUARANTEE"
            if unguided != (row["action"] == "STOP"):
                raise ValueError(f"STOP: несогласованная защита {key}")
            if unguided and any(row[n] is not None for n in maybe):
                raise ValueError(f"STOP: гарантия в строке NO_GUARANTEE {key}")
            if not unguided:
                if any(row[n] is None for n in maybe):
                    raise ValueError(f"UNKNOWN: отсутствуют поля гарантии {key}")
                if not 0 <= row["confirmed"] <= row["required"] or (
                    row["gate"] == "ADMITTED") != (row["required"] == row["confirmed"]):
                    raise ValueError(f"STOP: неверный итог подтверждений {key}")
        row["phases"] = measure_phases(row, previous)
        ledger[key] = row
    if ledger.keys() != expected:
        raise ValueError(f"UNKNOWN: неполная ось {path.name}")
    return ledger


def read_orders(path, ledger):
    fields = (
        "active", "selected", "mark", "old", "target", "initial", "limit", "required",
        "conditional", "sent", "price", "filled", "after", "close", "dividend", "sale",
    )
    out = {key: {} for key in ledger}
    for raw in csv_rows(path, set(("model", "budget", "step", "key", *fields)), compressed=True):
        key = (raw["model"], raw["budget"], integer(raw, "step"))
        issue = raw["key"]
        if key not in out or not issue or issue in out[key]:
            raise ValueError(f"STOP: неверный или повторный выпуск для {key}")
        order = {field: integer(raw, field, field in ("limit", "required", "price")) for field in fields}
        if order["after"] != order["old"] + order["filled"] or min(order["old"], order["after"]) < 0:
            raise ValueError(f"STOP: неверное количество {key}, {issue}")
        if order["filled"] and order["price"] is None:
            raise ValueError(f"UNKNOWN: отсутствует цена исполнения {key}, {issue}")
        if min(order["mark"], order["close"]) <= 0 or (order["filled"] and order["price"] <= 0):
            raise ValueError(f"STOP: неположительная цена оценки {key}, {issue}")
        out[key][issue] = order
    if not all(out.values()):
        raise ValueError(f"UNKNOWN: неполная ось {path.name}")
    return out
