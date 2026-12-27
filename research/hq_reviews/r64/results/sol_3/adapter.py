"""Права двух изолированных вымышленных контролей на одной сессии"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[2]
ROOT = HERE.parents[4]
PRACTICE = HQ / "r64/practice.py"
REQUEST_FIELDS = frozenset(("op", "model", "signal", "date", "days", "account", "universe", "coverage", "events"))
ACCOUNT_FIELDS = frozenset(("model", "date", "cash_micro", "unsettled", "rights", "stock", "marks_cents", "nav_micro"))


def load_source(name, path):
    spec = spec_from_file_location(name, path)
    result = module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


practice = load_source("r64_practice_for_rights", PRACTICE)
_rights = practice.kernel("sol_3")


def failure(status, keys, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason} for key in sorted(map(str, keys))]}


def check_cash_control(account):
    stock = account["stock"]
    if isinstance(stock, dict) and stock:
        return failure("STOP", ["account/stock"], "CASH_CONTROL_WITH_STOCK")
    for queue in ("rights", "unsettled"):
        rows = account[queue]
        if isinstance(rows, list) and any(isinstance(r, dict) and type(r.get("amount_micro")) is int
                                          and r["amount_micro"] > 0 for r in rows):
            return failure("STOP", [f"account/{queue}"], "CASH_CONTROL_WITH_POSITIVE_STOCK_CLAIMS")
    return None


def process(request):
    """Вернуть ответ R58 для буквы E или C без изменения счета и событий"""
    if not isinstance(request, dict):
        return failure("STOP", ["request"], "EXPECTED_RIGHTS_REQUEST")
    if missing := REQUEST_FIELDS - request.keys():
        return failure("UNKNOWN", missing, "MISSING_SOURCE")
    if extra := request.keys() - REQUEST_FIELDS:
        return failure("STOP", extra, "OUTSIDE_RIGHTS_CONTRACT")
    account = request["account"]
    if isinstance(account, dict) and (missing := ACCOUNT_FIELDS - account.keys()):
        return failure("UNKNOWN", [f"account/{key}" for key in missing], "MISSING_SOURCE")
    if request["model"] == "C" and isinstance(account, dict) and account["model"] == "C":
        if conflict := check_cash_control(account):
            return conflict
    response = _rights(request)
    if response["status"] == "STOP" and all(row["reason"].startswith("MISSING_FIELD/") for row in response["issues"]):
        return dict(response, status="UNKNOWN")
    return response
