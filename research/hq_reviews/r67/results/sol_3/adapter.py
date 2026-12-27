"""Датированные срезы прав и проверка совместных изменений исходных строк"""

import hashlib
import json
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[2]
ROOT = HERE.parents[4]
ACTION_KEYS = ("universe", "coverage", "events")
CASE_PATH = HQ / "r67/control_case.py"
BASE_RULES = HQ / "r58/results/sol_3/adapter.py"
R64_RIGHTS = HQ / "r64/results/sol_3/adapter.py"

# Хеши пары и нормированного среза actions из трех вызовов Example.inputs
# Повтор сверяет их с закрепленным экземпляром до обработки вымышленных прав
FIXTURES = {
    ("2019-12-31", "2020-01-08", "SYN.001"): (
        "88b7e718524727dc4cadc706fb951b3e7729862d522a6596fa55d6f84a3000e8",
        "a99ce96688d699cfa4489f7838e3ae8aaa908124244e1d29e33fc8be2799dde7",
    ),
    ("2020-05-29", "2020-06-05", "SYN.016"): (
        "a42908ced6a63c74a23a94e49858284c27ae80f04ea325cd2af82f621aa71e44",
        "223b72db174271af12401e8b3b03ae9b2fbbb088713b9514c76e48e8706c0b79",
    ),
    ("2020-11-30", "2020-12-07", "SYN.003"): (
        "528c31b44c1d3c92c1bf3abd6d71040d634f5917c094582e5f8561c7474c8696",
        "b55cdb0ea975bc7bd19f48629c8317e38b03d84d7878c9e2a4dd7f485c5611a5",
    ),
}


def load_source(name, path):
    spec = spec_from_file_location(name, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


rules = load_source("r58_rules_for_r67_rights", BASE_RULES)
_previous = load_source("r64_adapter_for_r67_rights", R64_RIGHTS)
need = rules.require


def refusal(error):
    return {"status": error.status, "issues": [error.issue]}


def digest(obj):
    try:
        payload = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as err:
        raise rules.ContractError("STOP", "fixture", "INVALID_FIXTURE_ENCODING") from err
    return hashlib.sha256(payload).hexdigest()


def actions_digest(actions):
    normalized = {name: sorted(actions[name], key=lambda row: row["security_id"]) for name in ACTION_KEYS}
    return digest(normalized)


def action_slice(signal, date, universe, coverage, events):
    """Вернуть три независимые таблицы одной даты или диагностику отказа"""
    try:
        rules.iso(signal, "signal")
        rules.iso(date, "date")
        need(signal < date, f"{signal}/{date}", "DAY_NOT_AFTER_SIGNAL")
        rules.tape(signal, date, universe, coverage, events)
        return deepcopy(dict(universe=universe, coverage=coverage, events=events))
    except rules.ContractError as err:
        return refusal(err)


def process(request):
    """Передать прежнему обработчику исходный счет с буквой E или C"""
    return _previous.process(request)


def prepare(actions, pair, quantity):
    """Подтвердить исходный срез и разрешить замену одного вымышленного права"""
    try:
        need(type(quantity) is int and quantity >= 0, "quantity", "EXPECTED_NONNEGATIVE_INTEGER")
        need(isinstance(pair, dict) and pair.get("scope") == "SYNTHETIC_ONLY", "pair/scope", "EXPECTED_SYNTHETIC_SCOPE")
        key = tuple(pair.get(field) for field in ("signal", "date", "security_id"))
        need(all(isinstance(value, str) and value for value in key), "pair", "INVALID_PAIR_KEY")
        signal, day, sid = key
        identifier = "/".join(key)
        need(key in FIXTURES, identifier, "PAIR_OUTSIDE_PINNED_EXAMPLE")
        expected_pair, expected_slice = FIXTURES[key]
        need(digest(pair) == expected_pair, identifier, "PAIR_OR_CHANGES_MISMATCH")
        need(isinstance(actions, dict), identifier, "EXPECTED_ACTION_SLICE")
        missing = sorted(set(ACTION_KEYS) - actions.keys())
        if missing:
            raise rules.ContractError("UNKNOWN", f"{identifier}/{missing[0]}", "MISSING_ACTION_FIELD")
        need(actions.keys() == set(ACTION_KEYS), identifier, "ACTION_FIELDS_OUTSIDE_CONTRACT")
        data = action_slice(signal, day, **actions)
        if "status" in data:
            return data
        original = next((row for row in data["events"] if row["security_id"] == sid), None)
        need(original is not None, identifier, "ORIGINAL_EVENT_MISSING", "UNKNOWN")
        need(original == pair["original"]["event"], identifier, "ORIGINAL_EVENT_MISMATCH")
        need(actions_digest(data) == expected_slice, identifier, "ACTION_SLICE_MISMATCH")
        if quantity:
            original.update(pair["changes"]["event"])
        return dict(status="OK", data=data, date=day, security_id=sid, quantity=quantity, applied=quantity > 0)
    except rules.ContractError as err:
        return refusal(err)
