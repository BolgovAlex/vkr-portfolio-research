from copy import deepcopy
from decimal import Decimal
from functools import cache
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys


HQ = Path(__file__).resolve().parents[3]
NAMESPACE = "_r67_sol2_" + sha256(str(HQ).encode()).hexdigest()[:16]
CONFIRM_FIELDS = {"status", "data", "date", "security_id", "quantity", "applied"}
SLICES = {"actions": ("events", "event"), "prices": ("closes", "close")}
ROLE_SOURCE = {
    "decision": "r64/results/sol_1/adapter.py",
    "rights": "r64/results/sol_3/adapter.py",
    "close": "r64/results/sol_4/adapter.py",
}
MICRO = 1_000_000


@cache
def load(name, relative):
    module_name = NAMESPACE + "_" + name
    spec = spec_from_file_location(module_name, HQ / relative)
    instance = module_from_spec(spec)
    sys.modules[module_name] = instance
    try:
        spec.loader.exec_module(instance)
    except Exception:
        sys.modules.pop(module_name, None)
        raise
    return instance


def base():
    return load("accounting", "r64/results/sol_2/adapter.py")


def case():
    return load("example", "r67/control_case.py")


def pinned(role):
    return load(role, ROLE_SOURCE[role]).process


def process(request):
    """Один переход advance в формате R58 для одиночной книги E или C"""
    return base().process(request)


class Rejected(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.answer = {"status": status, "issues": [{"key": key, "reason": reason}]}


def need(condition, key, reason, status="STOP"):
    if not condition:
        raise Rejected(status, key, reason)


def check_synthetic(data, key, ids):
    """Контроллер принимает только выпуски согласованного вымышленного набора"""
    for name in ("universe", "events", "coverage", "closes", "execution"):
        if name in data:
            rows = data[name]
            need(isinstance(rows, list) and all(isinstance(row, dict) and row.get("security_id") in ids
                                              for row in rows), key + "/" + name, "Вход вне вымышленного множества выпусков")
            if name in ("universe", "coverage"):
                need(len(rows) == len(ids) and {row["security_id"] for row in rows} == ids,
                     key + "/" + name, "В срезе нет полного вымышленного состава", "UNKNOWN")
    if "marks_cents" in data:
        marks = data["marks_cents"]
        need(isinstance(marks, dict) and marks.keys() <= ids,
             key + "/marks_cents", "Отметка вне вымышленного множества выпусков")


def wanted_slice(side, source, pair, quantity):
    """Проверяет исходную строку и возвращает точное ожидаемое изменение среза"""
    bucket, name = SLICES[side]
    key = f"joint/{pair['date']}/{pair['security_id']}/{side}/original"
    target = [(i, row) for i, row in enumerate(source[bucket]) if row["security_id"] == pair["security_id"]]
    need(bool(target), key, "Отсутствует исходная строка события или цены", "UNKNOWN")
    need(len(target) == 1, key, "Дубликат исходной строки события или цены")
    i, row = target[0]
    need((row.get("signal"), row.get("date")) == (pair["signal"], pair["date"]),
         key, "Исходная строка привязана к другой дате или сигналу")
    original = pair["original"][name]
    if side == "prices" and row.get("source_close_usd") in (None, "", "UNKNOWN"):
        remaining = {k: v for k, v in row.items() if k != "source_close_usd"}
        expected_fields = {k: v for k, v in original.items() if k != "source_close_usd"}
        need(remaining == expected_fields, key, "Подменена исходная строка")
        raise Rejected("UNKNOWN", key + "/source_close_usd", "Отсутствует исходная цена")
    need(row == original, key, "Подменена исходная строка")
    expected = deepcopy(source)
    if quantity > 0:
        expected[bucket][i].update(pair["changes"][name])
    return expected


def dependency_for(request, pair):
    key = f"joint/{request['date']}/{pair['security_id']}"
    need(pair["signal"] == request["signal"] and pair["date"] == request["date"],
         key, "Совместное событие привязано к другой дате или сигналу")
    need(not request["orders"], key + "/orders", "Совместное событие пересекается с заявками")
    stock = request["account"]["stock"]
    quantity = stock.get(pair["security_id"], 0)
    need(type(quantity) is int and quantity >= 0, key + "/quantity", "Количество до событий должно быть целым и неотрицательным")
    return {"date": pair["date"], "security_id": pair["security_id"],
            "quantity": quantity, "applied": quantity > 0}


def check_confirmation(answer, expected, dependency, key):
    need(isinstance(answer, dict), key, "Нет подтверждения подготовленного среза", "UNKNOWN")
    missing = CONFIRM_FIELDS - answer.keys()
    need(not missing, key + "/" + min(missing, default="confirm"), "Нет обязательного поля подтверждения", "UNKNOWN")
    need(answer["status"] == "OK", key, "Подтверждение не имеет статуса OK")
    for field, value in dependency.items():
        need(type(answer[field]) is type(value) and answer[field] == value,
             key + "/" + field, "Подтверждение расходится с ключом, остатком или зависимостью")
    need(answer["data"] == expected, key + "/data", "Изменение данных расходится с согласованным срезом")


def prepare(side, handler, source, pair, dependency, expected):
    key = f"joint/{dependency['date']}/{dependency['security_id']}/{side}"
    given_data, given_pair = deepcopy(source), deepcopy(pair)
    answer = handler(given_data, given_pair, dependency["quantity"])
    need(given_data == source and given_pair == pair, key + "/request", "Подготовка изменила переданные объекты")
    if base().valid_refusal(answer):
        return deepcopy(answer)
    check_confirmation(answer, expected, dependency, key)
    return deepcopy(answer)


def prepare_joint(request, incoming, reference, prepare_actions, prepare_prices):
    actions, prices, pair = incoming
    key = f"joint/{request['date']}"
    need(pair == reference, key + "/pair", "Отсутствует или изменено закрепленное совместное событие")
    if pair is None:
        return actions, prices, None
    dependency = dependency_for(request, pair)
    need(not (prices["execution"] or prices["settlement"]), key + "/execution",
         "В специальную дату не должно быть исполнения или новой строки расчета")
    quantity = dependency["quantity"]
    wanted_actions = wanted_slice("actions", actions, pair, quantity)
    wanted_prices = wanted_slice("prices", prices, pair, quantity)
    confirmed_actions = prepare("actions", prepare_actions, actions, pair, dependency, wanted_actions)
    if confirmed_actions["status"] != "OK":
        return confirmed_actions
    confirmed_prices = prepare("prices", prepare_prices, prices, pair, dependency, wanted_prices)
    if confirmed_prices["status"] != "OK":
        return confirmed_prices
    return confirmed_actions["data"], confirmed_prices["data"], {
        "pair": deepcopy(pair), "dependency": dependency,
        "actions": confirmed_actions, "prices": confirmed_prices,
    }


def check_joint_output(joint, income, market, advance, start):
    dep, pair = joint["dependency"], joint["pair"]
    sid, day, quantity = dep["security_id"], dep["date"], dep["quantity"]
    key = f"joint/{day}/{sid}"
    account = advance["account"]
    need(account["stock"] == start["stock"] and not market["fills"], key + "/stock",
         "Совместное событие изменило акции или создало исполнение")
    earned = [r for r in income["earned"] if (r["security_id"], r["origin"]) == (sid, day)]
    if not quantity:
        need(not any(r["amount_micro"] for r in earned) and sid not in market["prices_cents"],
             key, "При нулевой позиции возникло положительное право или запрошена спорная цена")
        return
    event = pair["changes"]["event"]
    amount = Decimal(event["cash_per_share_usd"]) * quantity * MICRO
    claim = {"security_id": sid, "origin": day, "planned": event["scheduled_date"], "amount_micro": int(amount)}
    need(earned == [claim] and claim in account["rights"], key + "/earned",
         "Начисление или очередь не совпали с остатком до события")
    price = int(Decimal(pair["changes"]["close"]["admissible_close_usd"]) * 100)
    need(market["prices_cents"].get(sid) == price == account["marks_cents"].get(sid),
         key + "/price", "В учете использована другая цена")


def drive(model, windows, at_signal, inputs, decision, rights, close, prepare_actions, prepare_prices, save):
    """Передает один счет между решениями и закрывает совместное событие целиком"""
    bridge = base()
    practice = case().practice
    days = [d for window in practice.windows() for d in window["days"]]
    ids = set(practice.IDS)
    dependencies = []

    @cache
    def expected_cases():
        return case().Example().cases

    def decide(request):
        signal = request["signal"]
        key = f"{model}/{signal}/at_signal"
        data = bridge.sliced(at_signal, (signal,), key)
        if bridge.valid_refusal(data):
            return data
        if invalid := bridge.check_fields(data, bridge.SIGNAL_FIELDS, key):
            return invalid
        try:
            check_synthetic(data, key, ids)
        except Rejected as error:
            return error.answer
        return bridge.invoke(decision, {"op": "decision", **request, **data}, f"{model}/{signal}/decision")

    def step(request):
        day, signal = request["date"], request["signal"]
        key = f"{model}/{day}"
        incoming = bridge.sliced(inputs, (signal, day), key + "/inputs")
        if bridge.valid_refusal(incoming):
            return incoming
        try:
            need(isinstance(incoming, (tuple, list)) and len(incoming) == 3, key + "/inputs",
                 "Требуются срез прав, срез цен и совместная строка или None")
            for name, data, fields in (("actions", incoming[0], bridge.ACTION_FIELDS),
                                       ("prices", incoming[1], bridge.PRICE_FIELDS)):
                if invalid := bridge.check_fields(data, fields, key + "/" + name):
                    return invalid
                check_synthetic(data, key + "/" + name, ids)
            prepared = prepare_joint(request, incoming, expected_cases().get(day), prepare_actions, prepare_prices)
        except Rejected as error:
            return error.answer
        if bridge.valid_refusal(prepared):
            return prepared
        actions, prices, joint = prepared
        start = {k: request[k] for k in ("model", "signal", "date", "account")}
        start["days"] = days
        income = bridge.invoke(rights, {"op": "rights", **start, **actions}, key + "/rights")
        if income["status"] != "OK":
            return income
        orders = request["orders"]
        market = bridge.invoke(close, {"op": "close", **start, "orders": orders, **prices}, key + "/close")
        if market["status"] != "OK":
            return {**market, "income": income}
        if release_fail := bridge.check_release(prices, market, day):
            return {**release_fail, "income": income, "market": market}
        advance = process({"op": "advance", **start, "orders": orders, "income": income, "market": market})
        if advance["status"] != "OK":
            return {**advance, "income": income, "market": market}
        answer = {"status": "OK", "income": income, "market": market, "advance": advance}
        if joint is not None:
            try:
                check_joint_output(joint, income, market, advance, request["account"])
            except Rejected as error:
                return {**error.answer, "income": income, "market": market}
            answer["joint"] = joint
        return answer

    def keep(row):
        accepted = deepcopy(row)
        save(row)
        need(accepted == row, f"{model}/{row['date']}/save", "Поставщик журнала изменил запись")
        if row["kind"] == "session" and "joint" in row["response"]:
            dependencies.append(deepcopy(row["response"]["joint"]["dependency"]))

    result = bridge.walker().walk(model, windows, decide, step, keep)
    return {**result, "dependencies": dependencies}
