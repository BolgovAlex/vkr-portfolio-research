"""Прием закрепленного ценового среза и отдельная подготовка условной отметки"""

import json
from copy import deepcopy
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROUND = HERE.parents[1]
SLICES_SHA256 = "c5ef006b4f955ffa52e26ad3504db78226fec21f261b20bc4cd1e012b139fa42"
ROW_LOCKS_SHA256 = "3827d894925ac090e76909e254d4e63b0b300ffef3c88e5af0bc4b62744988d6"
CASE_KEY_FIELDS = ("scope", "signal", "date", "security_id")
PRICE_FIELDS = {"closes", "execution", "settlement"}
VALUE_FIELDS = ("source_close_usd", "admissible_close_usd")
MISSING = (None, "", "UNKNOWN")


def load_module(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(value):
    canonical = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("ascii")).hexdigest()


def matches(value, expected):
    try:
        return digest(value) == expected
    except (TypeError, ValueError):
        return False


def row_locks(prices):
    """Фиксирует порядок, обязательные цены и остальные поля без копии их значений"""
    locked = []
    for row in prices["closes"]:
        values = {name: digest(row[name]) for name in VALUE_FIELDS if row.get(name) not in MISSING}
        context = {name: value for name, value in row.items() if name not in values}
        locked.append({"security_id": row["security_id"], "values": values, "context": digest(context)})
    return locked


def read_pin(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f"Хеш закрепленного файла расходится {path.name}")
    return json.loads(raw)


@cache
def _pins():
    manifest = read_pin(ROUND / "slices.json", SLICES_SHA256)
    locked = read_pin(HERE / "price_rows.json", ROW_LOCKS_SHA256)
    return manifest, locked


@cache
def _legacy_close():
    return load_module("r69_legacy_close", ROUND.parent / "r67/results/sol_4/adapter.py").process


def failure(status, key, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


def _case_identity(pair):
    return "/".join(str(pair.get(name, "?")) for name in ("signal", "date", "security_id"))


def _case_problem(pair, manifest):
    if pair is None:
        return failure("UNKNOWN", "pair", "PINNED_PAIR_MISSING")
    if not isinstance(pair, dict):
        return failure("STOP", "pair", "EXPECTED_PAIR_MAPPING")
    key = _case_identity(pair)
    if any(pair.get(name) in MISSING for name in CASE_KEY_FIELDS):
        return failure("UNKNOWN", key, "PAIR_KEY_MISSING")
    day = pair["date"]
    expected = manifest["cases"].get(day) if isinstance(day, str) else None
    if expected is None or any(pair[name] != expected[name] for name in CASE_KEY_FIELDS):
        return failure("STOP", key, "PAIR_OUTSIDE_PINNED_SCOPE")
    if "scenario" in expected and pair.get("scenario") in MISSING:
        return failure("UNKNOWN", key, "PAIR_SCENARIO_MISSING")
    for section in ("original", "changes"):
        side = pair.get(section)
        if side is None or (isinstance(side, dict) and side.get("close") is None):
            return failure("UNKNOWN", f"{key}/{section}/close", "PAIR_PRICE_ROW_MISSING")
        if not isinstance(side, dict):
            return failure("STOP", f"{key}/{section}", "INVALID_PAIR_COMPONENT")
    session = manifest["sessions"][day]
    if session["signal"] != pair["signal"] or not matches(pair, session["pair"]):
        return failure("STOP", key, "PINNED_PAIR_CONFLICT")
    return None


def _slice_problem(prices, key):
    if prices is None:
        return failure("UNKNOWN", key, "PRICE_SLICE_MISSING")
    if not isinstance(prices, dict) or prices.keys() - PRICE_FIELDS:
        return failure("STOP", key, "INVALID_PRICE_SLICE_FIELDS")
    for field in ("execution", "settlement", "closes"):
        value = prices.get(field)
        if value is None:
            return failure("UNKNOWN", f"{key}/{field}", "PRICE_SLICE_FIELD_MISSING")
        if not isinstance(value, list):
            return failure("STOP", f"{key}/{field}", "EXPECTED_ROW_LIST")
        if field != "closes" and value:
            return failure("STOP", f"{key}/{field}", "EXECUTION_OR_SETTLEMENT_ON_CASE_DATE")
    return None


def _row_problem(row, pair, expected, seen, missing):
    key = _case_identity(pair)
    if not isinstance(row, dict):
        return failure("STOP", f"closes/{key}", "INVALID_PRICE_ROW")
    issue = row.get("security_id")
    row_key = f"{pair['signal']}/{pair['date']}/{issue}"
    if not isinstance(issue, str) or issue not in expected:
        return failure("STOP", row_key, "PRICE_ROW_OUTSIDE_PINNED_SLICE")
    if issue in seen:
        return failure("STOP", row_key, "DUPLICATE_PRICE_ROW")
    if row.get("signal") != pair["signal"] or row.get("date") != pair["date"]:
        return failure("STOP", row_key, "PRICE_ROW_DATE_CONFLICT")
    seen[issue] = row
    locked = expected[issue]
    values = locked["values"]
    context = {name: value for name, value in row.items() if name not in values}
    if not matches(context, locked["context"]):
        return failure("STOP", row_key, "ORIGINAL_CLOSE_CONFLICT")
    for field, checksum in values.items():
        value = row.get(field)
        if value in MISSING:
            missing.append(f"{row_key}/{field}")
        elif not matches(value, checksum):
            return failure("STOP", f"{row_key}/{field}", "ORIGINAL_CLOSE_CONFLICT")
    return None


def _validate(prices, pair, manifest, locked):
    """Проверка с переданной описью для внутренних вымышленных испытаний"""
    problem = _case_problem(pair, manifest)
    if problem:
        return problem
    key = _case_identity(pair)
    problem = _slice_problem(prices, key)
    if problem:
        return problem
    expected = {row["security_id"]: row for row in locked[pair["date"]]}
    seen = {}
    missing = []
    for row in prices["closes"]:
        problem = _row_problem(row, pair, expected, seen, missing)
        if problem:
            return problem
    if tuple(seen) != tuple(issue for issue in expected if issue in seen):
        return failure("STOP", f"closes/{key}", "PRICE_ROW_ORDER_CONFLICT")
    absent = [issue for issue in expected if issue not in seen]
    if absent:
        issue = pair["security_id"] if pair["security_id"] in absent else absent[0]
        return failure("UNKNOWN", f"{pair['signal']}/{pair['date']}/{issue}", "ORIGINAL_CLOSE_ROW_MISSING")
    if missing:
        return failure("UNKNOWN", missing[0], "ORIGINAL_CLOSE_VALUE_MISSING")
    if seen[pair["security_id"]] != pair["original"]["close"]:
        return failure("STOP", key, "ORIGINAL_PAIR_CLOSE_CONFLICT")
    if not matches(prices, manifest["sessions"][pair["date"]]["prices"]):
        return failure("STOP", f"prices/{key}", "PINNED_PRICE_SLICE_CONFLICT")
    return {"status": "OK"}


def _prepare(prices, pair, quantity, manifest, locked):
    verdict = _validate(prices, pair, manifest, locked)
    if verdict["status"] != "OK":
        return verdict
    if type(quantity) is not int or quantity < 0:
        return failure("STOP", _case_identity(pair), "INVALID_QUANTITY")
    data = deepcopy(prices)
    day = pair["date"]
    issue = pair["security_id"]
    if quantity > 0:
        selected = next(row for row in data["closes"] if row["security_id"] == issue)
        selected.update(deepcopy(manifest["cases"][day]["changes"]["close"]))
    return {"status": "OK", "date": day, "security_id": issue, "quantity": quantity,
            "applied": quantity > 0, "data": data}


def _call_with_pins(check, *values):
    try:
        pins = _pins()
    except OSError:
        return failure("UNKNOWN", "price_input_manifest", "PINNED_FILE_MISSING")
    except ValueError:
        return failure("STOP", "price_input_manifest", "PINNED_FILE_CONFLICT")
    return check(*values, *pins)


def validate(data, pair):
    """Проверяет цены и исходную строку без позиции счета"""
    return _call_with_pins(_validate, data, pair)


def prepare(data, pair, quantity):
    """Готовит копию одного проверенного среза для будущего контроллера"""
    return _call_with_pins(_prepare, data, pair, quantity)


def process(request):
    """Передает запрос close принятому интерфейсу R67"""
    return _legacy_close()(request)
