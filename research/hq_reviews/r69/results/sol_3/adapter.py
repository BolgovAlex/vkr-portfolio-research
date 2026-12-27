"""Прием закрепленного среза прав и подготовка одной условной замены"""

from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path


HQ = Path(__file__).resolve().parents[3]
MANIFEST_PATH = "research/hq_reviews/r69/slices.json"
MANIFEST_SHA256 = "c5ef006b4f955ffa52e26ad3504db78226fec21f261b20bc4cd1e012b139fa42"
ACTION_FIELDS = {"universe", "coverage", "events"}


def load_source(name, path):
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


previous = load_source("r67_actions_for_r69", HQ / "r67/results/sol_3/adapter.py")
rules = previous.rules
need = rules.require


def _manifest():
    try:
        raw = (HQ.parents[1] / MANIFEST_PATH).read_bytes()
    except FileNotFoundError as error:
        raise rules.ContractError("UNKNOWN", MANIFEST_PATH, "MISSING_PINNED_MANIFEST") from error
    need(sha256(raw).hexdigest() == MANIFEST_SHA256, MANIFEST_PATH, "PINNED_MANIFEST_MISMATCH")
    return json.loads(raw)


def _binding(data, pair, manifest, scope):
    need(pair is not None, "pair", "MISSING_PAIR", "UNKNOWN")
    need(isinstance(pair, dict), "pair", "EXPECTED_PAIR")
    signal, day, sid = (pair.get(k) for k in ("signal", "date", "security_id"))
    need(all(isinstance(value, str) and value for value in (signal, day, sid)), "pair", "INVALID_PAIR_KEY")
    key = f"{signal}/{day}/{sid}"
    need(pair.get("scope") == scope, key, "PAIR_SCOPE_OUTSIDE_SOURCE")
    rules.iso(signal, key)
    rules.iso(day, key)
    sessions = manifest["sessions"]
    session = sessions.get(day)
    need(session is not None and session["signal"] == signal and signal < day, key, "DAY_OUTSIDE_SIGNAL")
    case = manifest["cases"].get(day)
    need(case is not None and case["security_id"] == sid, key, "PAIR_OUTSIDE_PINNED_SOURCE")
    first_day = min(t for t, entry in sessions.items() if entry["signal"] == signal)
    need(day != first_day, key, "PAIR_ON_EXECUTION_DAY")
    # Подпись включает обе стороны пары. Содержимое цен здесь не разбирается
    need(previous.digest(pair) == session["pair"], key, "PAIR_OR_CHANGES_MISMATCH")

    need(data is not None, key, "MISSING_ACTION_SLICE", "UNKNOWN")
    need(isinstance(data, dict), key, "EXPECTED_ACTION_SLICE")
    missing = sorted(name for name in ACTION_FIELDS if data.get(name) is None)
    if missing:
        raise rules.ContractError("UNKNOWN", f"{key}/{missing[0]}", "MISSING_ACTION_FIELD")
    need(data.keys() == ACTION_FIELDS, key, "ACTION_FIELDS_OUTSIDE_CONTRACT")
    universe = rules.rows(data["universe"], f"{key}/universe")
    need(any(row.get("security_id") == sid for row in universe), key, "ORIGINAL_SECURITY_MISSING", "UNKNOWN")
    try:
        rules.tape(signal, day, **data)
    except rules.ContractError as error:
        if error.issue["reason"] == "COVERAGE_EVENT_MISMATCH":
            absent_key = error.issue["key"]
            reported = any(
                f"{day}/{row.get('security_id')}" == absent_key
                and row.get("event_rows") == "1" and row.get("source_observation") == "REPORTED"
                for row in data["coverage"]
            )
            absent = all(f"{day}/{row.get('security_id')}" != absent_key for row in data["events"])
            if reported and absent:
                raise rules.ContractError("UNKNOWN", absent_key, "REPORTED_EVENT_MISSING") from error
        raise
    original = next((row for row in data["events"] if row["security_id"] == sid), None)
    need(original is not None, key, "ORIGINAL_EVENT_MISSING", "UNKNOWN")
    expected = case["original"]["event"]
    missing = sorted(expected.keys() - original.keys())
    if missing:
        raise rules.ContractError("UNKNOWN", f"{key}/{missing[0]}", "MISSING_ORIGINAL_FIELD")
    need(original == expected, key, "ORIGINAL_EVENT_MISMATCH")
    need(previous.digest(data) == session["actions"], key, "ACTION_SLICE_MISMATCH")
    return day, sid


def validate(data, pair):
    """Проверить все исходные строки по описи без позиции и без замены"""
    try:
        _binding(data, pair, _manifest(), "SCENARIO_ONLY")
    except rules.ContractError as error:
        return previous.refusal(error)
    return {"status": "OK"}


def _prepare(data, pair, quantity, manifest, scope):
    try:
        day, sid = _binding(data, pair, manifest, scope)
        rules.nonnegative(quantity, f"{day}/{sid}/quantity")
    except rules.ContractError as error:
        return previous.refusal(error)
    result = deepcopy(data)
    if quantity > 0:
        original = next(row for row in result["events"] if row["security_id"] == sid)
        original.update(pair["changes"]["event"])
    return dict(status="OK", date=day, security_id=sid, quantity=quantity, applied=quantity > 0, data=result)


def prepare(data, pair, quantity):
    """Подготовить копию с одной заменой для будущего совместного обновления"""
    try:
        manifest = _manifest()
    except rules.ContractError as error:
        return previous.refusal(error)
    return _prepare(data, pair, quantity, manifest, "SCENARIO_ONLY")


def process(request):
    """Прежний расчет прав с сохранением контракта E и C"""
    return previous.process(request)
