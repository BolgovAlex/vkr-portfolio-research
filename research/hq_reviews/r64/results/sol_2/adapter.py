from copy import deepcopy
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


HQ = Path(__file__).resolve().parents[3]
BOOKS = ("E", "C")
SCOPE_NAME = "_r64_sol2_" + sha256(str(HQ).encode()).hexdigest()[:16]
ADVANCE_FIELDS = {"op", "model", "signal", "date", "days", "account", "orders", "income", "market"}
SIGNAL_FIELDS = {"universe", "marks_cents"}
ACTION_FIELDS = {"universe", "coverage", "events"}
PRICE_FIELDS = {"closes", "execution", "settlement"}


@cache
def load(name, file):
    module_name = SCOPE_NAME + "_" + name
    spec = spec_from_file_location(module_name, file)
    module = module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return module


def practice():
    return load("practice", HQ / "r64/practice.py")


def walker():
    return load("walk", HQ / "r63/results/sol_2/adapter.py")


@cache
def advance_kernel():
    return practice().kernel("sol_2")


def refusal(status, key, reason, **parts):
    return {"status": status, "issues": [{"key": key, "reason": reason}], **parts}


def process(request):
    """Принимает полный ответ оценки и прав на своем входящем счете"""
    if not isinstance(request, dict):
        return refusal("STOP", "request", "Ожидается объект запроса")
    missing = ADVANCE_FIELDS - request.keys()
    if missing:
        return refusal("UNKNOWN", "advance/" + min(missing), "Отсутствует обязательное поле")
    if request.keys() != ADVANCE_FIELDS or request["op"] != "advance" or request["model"] not in BOOKS:
        return refusal("STOP", "advance", "Неверная схема или контрольная книга")
    try:
        return advance_kernel()(deepcopy(request))
    except (OSError, ImportError) as error:
        return refusal("UNKNOWN", "advance/kernel", type(error).__name__)


def valid_refusal(answer):
    return (isinstance(answer, dict) and answer.get("status") in ("STOP", "UNKNOWN")
            and isinstance(answer.get("issues"), list) and bool(answer["issues"])
            and all(isinstance(issue, dict) and all(isinstance(issue.get(k), str) and issue[k]
                    for k in ("key", "reason")) for issue in answer["issues"]))


def invoke(handler, request, key):
    snapshot = deepcopy(request)
    try:
        answer = handler(snapshot)
    except Exception as error:
        answer = getattr(error, "answer", None)
        if not valid_refusal(answer):
            status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
            return refusal(status, key, f"{type(error).__name__}: {error}")
    if snapshot != request:
        return refusal("STOP", key + "/request", "Обработчик изменил переданный запрос")
    if valid_refusal(answer) or isinstance(answer, dict) and answer.get("status") == "OK":
        return deepcopy(answer)
    return refusal("STOP", key, "Неверный ответ обработчика")


def sliced(handler, args, key):
    try:
        value = handler(*args)
    except Exception as error:
        answer = getattr(error, "answer", None)
        if valid_refusal(answer):
            return deepcopy(answer)
        status = "UNKNOWN" if isinstance(error, (FileNotFoundError, KeyError)) else "STOP"
        return refusal(status, key, f"{type(error).__name__}: {error}")
    return deepcopy(value)


def check_fields(value, expected, key):
    if not isinstance(value, dict):
        return refusal("STOP", key, "Ожидается срез одной фазы")
    missing = expected - value.keys()
    if missing:
        return refusal("UNKNOWN", key + "/" + min(missing), "В срезе отсутствует обязательное поле")
    if value.keys() != expected:
        return refusal("STOP", key, "Срез содержит поля другой фазы")
    return None


def check_release(prices, market, when):
    """Связывает сроки из ценового среза с переданной очередью продажи"""
    for fill in market.get("fills", []):
        if fill["filled"] >= 0:
            continue
        key = f"settlement/{when}/{fill['security_id']}/release"
        rows = prices["settlement"]
        if not rows or "first_open_strictly_after" not in rows[0]:
            return refusal("UNKNOWN", key, "Нет срока из входного среза")
        if len(rows) != 1 or rows[0].get("sale_date") != when:
            return refusal("STOP", key, "Срок не связан однозначно с датой продажи")
        raw = rows[0]["first_open_strictly_after"]
        expected = None if raw in (None, "", "UNKNOWN") else raw
        actual = fill.get("release")
        if "release" not in fill or actual != expected:
            return refusal("STOP", key, f"Ожидалось {expected or 'UNKNOWN'}, получено {actual or 'UNKNOWN'}")
    return None


def drive(model, windows, at_signal, session, decision, rights, close, save):
    """Ведет одну книгу через датированные обработчики и журнал R63"""
    walk = walker().walk
    try:
        days = [d for window in practice().windows() for d in window["days"]]
    except (OSError, KeyError, ValueError) as error:
        def absent(request):
            return refusal("UNKNOWN", "calendar", type(error).__name__)

        return walk(model, windows, absent, absent, save)

    def decide(request):
        signal = request["signal"]
        key = f"{model}/{signal}/at_signal"
        data = sliced(at_signal, (signal,), key)
        if valid_refusal(data):
            return data
        invalid = check_fields(data, SIGNAL_FIELDS, key)
        if invalid:
            return invalid
        return invoke(decision, {"op": "decision", **request, **data}, f"{model}/{signal}/decision")

    def step(request):
        when, signal = request["date"], request["signal"]
        key = f"{model}/{when}"
        data = sliced(session, (signal, when), key + "/session")
        if valid_refusal(data):
            return data
        if not isinstance(data, (tuple, list)) or len(data) != 2:
            return refusal("STOP", key + "/session", "Нужны отдельные срезы прав и цен")
        actions, prices = data
        invalid = check_fields(actions, ACTION_FIELDS, key + "/actions")
        if invalid:
            return invalid
        start = {k: request[k] for k in ("model", "signal", "date", "account")}
        start["days"] = days
        income = invoke(rights, {"op": "rights", **start, **actions}, key + "/rights")
        if income["status"] != "OK":
            return income
        invalid = check_fields(prices, PRICE_FIELDS, key + "/prices")
        if invalid:
            return {**invalid, "income": income}
        orders = request["orders"]
        market = invoke(close, {"op": "close", **start, "orders": orders, **prices}, key + "/close")
        if market["status"] != "OK":
            return {**market, "income": income}
        invalid = check_release(prices, market, when)
        if invalid:
            return {**invalid, "income": income, "market": market}
        advanced = process({"op": "advance", **start, "orders": orders, "income": income, "market": market})
        if advanced["status"] != "OK":
            return {**advanced, "income": income, "market": market}
        return {"status": "OK", "advance": advanced, "income": income, "market": market}

    return walk(model, windows, decide, step, save)
