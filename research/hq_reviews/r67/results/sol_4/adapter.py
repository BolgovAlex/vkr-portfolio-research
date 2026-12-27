"""Датированный ценовой срез и проверка совместного искусственного события"""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


HQ = Path(__file__).resolve().parents[3]
PRICE_FIELDS = {"closes", "execution", "settlement"}


def load(name, path):
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(str(path))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


control = load("r67_sol4_control_case", HQ / "r67/control_case.py")
previous = load("r67_sol4_r64_close", HQ / "r64/results/sol_4/adapter.py")
_EXAMPLE = control.Example()
_SESSIONS = {row["signal"]: tuple(row["days"]) for row in _EXAMPLE.windows}
_CASES = deepcopy(_EXAMPLE.cases)
_ORIGINAL_CLOSES = {
    day: {row["security_id"]: row for row in _EXAMPLE.inputs(case["signal"], day)[1]["closes"]}
    for day, case in _CASES.items()
}


def failure(status, key, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


def price_slice(signal, date, closes, execution, settlement):
    """Проверяет один срез и передает расчетную строку только на первой сессии"""
    key = f"{signal}/{date}"
    days = _SESSIONS.get(signal) if isinstance(signal, str) else None
    if not days or date not in days:
        return failure("STOP", f"calendar/{key}", "DATE_OUTSIDE_SIGNAL_WINDOW")
    first = date == days[0]
    for name, rows in (("closes", closes), ("execution", execution), ("settlement", settlement)):
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            return failure("STOP", f"{name}/{key}", "EXPECTED_ROW_LIST")
    for name, rows in (("closes", closes), ("execution", execution)):
        seen = set()
        for row in rows:
            issue = row.get("security_id")
            row_key = f"{name}/{key}/{issue}"
            if not isinstance(issue, str) or not issue or row.get("signal") != signal or row.get("date") != date:
                return failure("STOP", row_key, "PRICE_KEY_OUTSIDE_SLICE")
            if issue in seen:
                return failure("STOP", row_key, "DUPLICATE_PRICE_KEY")
            seen.add(issue)
    if not first and execution:
        return failure("STOP", f"execution/{key}", "EXECUTION_OUTSIDE_FIRST_SESSION")
    if len(settlement) > 1:
        return failure("STOP", f"settlement/{date}", "DUPLICATE_SETTLEMENT_KEY")
    if settlement and settlement[0].get("sale_date") != date:
        return failure("STOP", f"settlement/{date}", "SETTLEMENT_KEY_OUTSIDE_SLICE")
    return deepcopy({"closes": closes, "execution": execution, "settlement": settlement if first else []})


def prepare(prices, pair, quantity):
    """Применяет только закрепленную искусственную замену для удерживаемого выпуска"""
    if not isinstance(pair, dict):
        return failure("STOP", "pair", "EXPECTED_SYNTHETIC_PAIR")
    signal, date, issue = (pair.get(field) for field in ("signal", "date", "security_id"))
    key = f"{signal}/{date}/{issue}"
    if type(quantity) is not int or quantity < 0:
        return failure("STOP", key, "INVALID_QUANTITY")
    trusted = _CASES.get(date) if isinstance(date, str) else None
    if trusted is None or pair != trusted:
        return failure("STOP", key, "UNPINNED_SYNTHETIC_PAIR")
    if not isinstance(prices, dict) or prices.keys() != PRICE_FIELDS:
        return failure("STOP", key, "INVALID_PRICES_FIELDS")
    if prices["execution"] != [] or prices["settlement"] != []:
        return failure("STOP", key, "ORDERS_OR_SETTLEMENT_AT_SYNTHETIC_EVENT")
    data = price_slice(signal, date, prices["closes"], prices["execution"], prices["settlement"])
    if "status" in data:
        return data
    expected = _ORIGINAL_CLOSES[date]
    received = {row["security_id"]: row for row in data["closes"]}
    missing = expected.keys() - received.keys()
    for security, row in received.items():
        row_key = f"{signal}/{date}/{security}"
        original = expected.get(security)
        if original is None:
            return failure("STOP", row_key, "NON_SYNTHETIC_CLOSE_KEY")
        if row == original:
            continue
        if (security == issue and row.get("source_close_usd") in (None, "", "UNKNOWN")
                and {**row, "source_close_usd": original["source_close_usd"]} == original):
            missing.add(security)
            continue
        return failure("STOP", row_key, "ORIGINAL_CLOSE_CONFLICT")
    if missing:
        missing_security = issue if issue in missing else min(missing)
        return failure("UNKNOWN", f"{signal}/{date}/{missing_security}", "ORIGINAL_CLOSE_MISSING")
    if quantity > 0:
        received[issue].update(trusted["changes"]["close"])
    return {"status": "OK", "data": data, "date": date, "security_id": issue,
            "quantity": quantity, "applied": quantity > 0}


def process(request):
    """Использует прежнее условное закрытие E/C на поданном срезе"""
    return previous.process(request)
