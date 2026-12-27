from copy import deepcopy
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys


HQ = Path(__file__).resolve().parents[3]
NAMESPACE = "_r69_sol2_" + sha256(str(HQ).encode()).hexdigest()[:16]
SLICES_SHA = "c5ef006b4f955ffa52e26ad3504db78226fec21f261b20bc4cd1e012b139fa42"
BOOKS = ("E", "C")


@cache
def load(name, relpath):
    module_name = NAMESPACE + "_" + name
    spec = spec_from_file_location(module_name, HQ / relpath)
    instance = module_from_spec(spec)
    sys.modules[module_name] = instance
    try:
        spec.loader.exec_module(instance)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return instance


def legacy():
    return load("controller", "r67/results/sol_2/adapter.py")


def bridge():
    return legacy().base()


def feed_module():
    return load("source", "r69/feed.py")


def digest(value):
    return feed_module().digest(value)


def _read_pins(path, expected_sha):
    try:
        raw = path.read_bytes()
    except FileNotFoundError as error:
        raise legacy().Rejected("UNKNOWN", "slices.json", "Нет закрепленной описи срезов") from error
    legacy().need(sha256(raw).hexdigest() == expected_sha, "slices.json", "SHA-256 описи расходится с закрепленным")
    return json.loads(raw)


def pinned_manifest():
    data = _read_pins(HQ / "r69/slices.json", SLICES_SHA)
    legacy().need(data["status"] == "NOT_GRANTED" and len(data["cases"]) == 3,
                  "slices.json/status", "Изменена область допуска или число пар")
    return data


def calendar(pins):
    days = {signal: [] for signal in sorted(pins["signals"])}
    for day, signatures in sorted(pins["sessions"].items()):
        signal = signatures["signal"]
        legacy().need(signal in days, f"slices.json/{day}/signal", "Дата ссылается на отсутствующий сигнал")
        days[signal].append(day)
    windows = [{"signal": s, "days": dates} for s, dates in days.items()]
    legacy().need(len(windows) == 12 and all(x["days"] for x in windows)
                  and len(pins["sessions"]) == 252 and windows[0]["signal"] == "2019-12-31"
                  and windows[-1]["days"][-1] == "2020-12-30"
                  and all(a["days"][-1] == b["signal"] for a, b in zip(windows, windows[1:])),
                  "slices.json/calendar", "Требуются 12 закрепленных сигналов и 252 перехода")
    return windows


def validate_calendar(model, windows, pins):
    legacy().need(model in BOOKS, "model", "Допустимы только независимые счета E и C")
    legacy().need(windows == calendar(pins), "slices.json/calendar", "Передан другой или неполный календарь")


def check_fields(value, expected, key):
    legacy().need(value is not None, key, "Нет обязательного среза", "UNKNOWN")
    if invalid := bridge().check_fields(value, expected, key):
        first = invalid["issues"][0]
        raise legacy().Rejected(invalid["status"], first["key"], first["reason"])


def confirm_digest(value, wanted, key):
    try:
        actual = digest(value)
    except (TypeError, ValueError) as error:
        raise legacy().Rejected("STOP", key, "Срез не представим в закрепленном формате JSON") from error
    legacy().need(actual == wanted, key, "Подпись среза расходится с описью")


def validate_signal(pins, signal, data):
    key = f"slices/{signal}/at_signal"
    legacy().need(signal in pins["signals"], key, "Неизвестный сигнал")
    check_fields(data, bridge().SIGNAL_FIELDS, key)
    confirm_digest(data, pins["signals"][signal], key)


def validate_inputs(pins, signal, day, incoming):
    """Проверяет только датированные источники, без счета и без изменения строк"""
    rules = legacy()
    key = f"slices/{day}"
    expected = pins["sessions"].get(day)
    rules.need(expected is not None and expected["signal"] == signal, key + "/signal", "День относится к другой сессии")
    rules.need(incoming is not None, key, "Нет обязательных срезов дня", "UNKNOWN")
    rules.need(isinstance(incoming, (tuple, list)) and len(incoming) == 3, key, "Нужны actions, prices и pair")
    actions, prices, pair = incoming
    check_fields(actions, bridge().ACTION_FIELDS, key + "/actions")
    check_fields(prices, bridge().PRICE_FIELDS, key + "/prices")
    reference = pins["cases"].get(day)
    if reference is None:
        rules.need(pair is None and expected["pair"] is None, key + "/pair", "Вне описи появилась совместная пара")
    else:
        rules.need(pair is not None, key + "/pair", "Нет обязательной совместной пары", "UNKNOWN")
        rules.need(pair == reference and pair["signal"] == signal and pair["date"] == day, key + "/pair",
                   "Изменен ключ или содержание совместной пары")
        confirm_digest(pair, expected["pair"], key + "/pair")
        rules.need(not prices["execution"] and not prices["settlement"],
                   key + "/execution", "Совместная пара пересекается с исполнением или расчетной строкой")
        for side, data in (("actions", actions), ("prices", prices)):
            bucket = rules.SLICES[side][0]
            rules.need(isinstance(data[bucket], list) and all(
                isinstance(row, dict) and isinstance(row.get("security_id"), str) for row in data[bucket]),
                key + "/" + side, "Неверная структура исходной строки")
            rules.wanted_slice(side, data, pair, 0)
    confirm_digest(actions, expected["actions"], key + "/actions")
    confirm_digest(prices, expected["prices"], key + "/prices")
    return actions, prices, pair


def _early_failure(model, answer):
    walker = bridge().walker()
    return {**walker.state(model, None, 0, 0, walker.GENESIS, **answer), "dependencies": []}


def drive(model, windows, at_signal, inputs, decision, rights, close, prepare_actions, prepare_prices, save):
    """Интерфейс будущей сборки с единственной опубликованной описью"""
    try:
        pins = pinned_manifest()
    except legacy().Rejected as error:
        return _early_failure(model, error.answer)
    return _drive_bound(pins, model, windows, at_signal, inputs, decision, rights, close, prepare_actions, prepare_prices, save)


def _drive_bound(pins, model, windows, at_signal, inputs, decision, rights, close, prepare_actions, prepare_prices, save):
    """Внутренний стык. В испытаниях используется независимая вымышленная опись"""
    old, core = legacy(), bridge()
    try:
        validate_calendar(model, windows, pins)
    except old.Rejected as error:
        return _early_failure(model, error.answer)
    days = [d for w in windows for d in w["days"]]
    dependencies = []

    def decide(request):
        signal = request["signal"]
        key = f"{model}/{signal}/at_signal"
        data = core.sliced(at_signal, (signal,), key)
        if core.valid_refusal(data):
            return data
        try:
            validate_signal(pins, signal, data)
        except old.Rejected as error:
            return error.answer
        decision_answer = core.invoke(decision, {"op": "decision", **request, **data}, f"{model}/{signal}/decision")
        if decision_answer["status"] != "OK":
            return decision_answer
        return {**decision_answer, "source": data}

    def step(request):
        when, signal = request["date"], request["signal"]
        key = f"{model}/{when}"
        incoming = core.sliced(inputs, (signal, when), key + "/inputs")
        if core.valid_refusal(incoming):
            return incoming
        try:
            original = validate_inputs(pins, signal, when, incoming)
            prepared = old.prepare_joint(request, original, pins["cases"].get(when), prepare_actions, prepare_prices)
        except old.Rejected as error:
            return error.answer
        if core.valid_refusal(prepared):
            return prepared
        actions, prices, joint = prepared
        start = {k: request[k] for k in ("model", "signal", "date", "account")}
        start["days"] = days
        income = core.invoke(rights, {"op": "rights", **start, **actions}, key + "/rights")
        if income["status"] != "OK":
            return income
        orders = request["orders"]
        market = core.invoke(close, {"op": "close", **start, "orders": orders, **prices}, key + "/close")
        if market["status"] != "OK":
            return {**market, "income": income}
        if failure := core.check_release(prices, market, when):
            return {**failure, "income": income, "market": market}
        advance = old.process({"op": "advance", **start, "orders": orders, "income": income, "market": market})
        if advance["status"] != "OK":
            return {**advance, "income": income, "market": market}
        answer = {"status": "OK", "income": income, "market": market, "advance": advance, "source": list(original)}
        if joint is not None:
            try:
                old.check_joint_output(joint, income, market, advance, request["account"])
            except old.Rejected as error:
                return {**error.answer, "income": income, "market": market}
            answer["joint"] = joint
        return answer

    def retain(row):
        accepted = deepcopy(row)
        save(row)
        old.need(accepted == row, f"{model}/{row['date']}/save", "Поставщик журнала изменил запись")
        if row["kind"] == "session" and "joint" in row["response"]:
            dependencies.append(deepcopy(row["response"]["joint"]["dependency"]))

    result = core.walker().walk(model, windows, decide, step, retain)
    return {**result, "dependencies": dependencies}
