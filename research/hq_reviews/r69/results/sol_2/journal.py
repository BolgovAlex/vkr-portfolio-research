from copy import deepcopy
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


_PATH = Path(__file__).with_name("adapter.py").resolve()
_SPEC = spec_from_file_location("_r69_journal_" + sha256(str(_PATH).encode()).hexdigest()[:16], _PATH)
api = module_from_spec(_SPEC)
_SPEC.loader.exec_module(api)


def verify_two(model, windows, left, left_tip, right, right_tip):
    """Проверяет уже сохраненные записи против закрепленной описи"""
    try:
        pins = api.pinned_manifest()
    except api.legacy().Rejected as error:
        return {**error.answer, "last_common": None, "account": None}
    return _verify_two_bound(pins, model, windows, left, left_tip, right, right_tip)


def _checked_joint(request, answer, original, key):
    actions, prices, pair = original
    old = api.legacy()
    joint = answer.get("joint")
    if pair is None:
        old.need(joint is None, key + "/joint", "В журнале появилась лишняя совместная пара")
        return actions, prices
    old.need(isinstance(joint, dict), key + "/joint", "Нет парного подтверждения в журнале", "UNKNOWN")
    old.need(joint.get("pair") == pair, key + "/joint/pair", "Подменена подтвержденная пара")
    dependency = old.dependency_for(request, pair)
    old.need(api.digest(joint.get("dependency")) == api.digest(dependency),
             key + "/joint/dependency", "Подменен остаток или признак применения")
    for side, source in (("actions", actions), ("prices", prices)):
        confirmation = joint.get(side)
        old.need(not api.bridge().valid_refusal(confirmation), key + "/joint/" + side,
                 "Закрытие записано после отказа подготовки")
        expected = old.wanted_slice(side, source, pair, dependency["quantity"])
        old.check_confirmation(confirmation, expected, dependency, key + "/joint/" + side)
    old.check_joint_output(joint, answer["income"], answer["market"], answer["advance"], request["account"])
    return joint["actions"]["data"], joint["prices"]["data"]


def _check_right_sources(request, actions, income, key):
    # Проверка строк и произведения ставки на входящий остаток, без вызова обработчика прав
    module = api.load("right_terms", "r58/results/sol_3/adapter.py")
    old = api.legacy()
    stock = request["account"]["stock"]
    expected = {}
    for event in actions["events"]:
        sid = event["security_id"]
        event_key = key + "/earned/" + sid
        old.need(event["date"] == request["date"] and event["signal"] == request["signal"],
                 event_key, "Строка права относится к другой сессии")
        try:
            terms = module.event_terms(event)
        except module.ContractError as error:
            raise old.Rejected(error.status, event_key, error.reason) from error
        q = stock.get(sid, 0)
        if terms.status != "OK":
            old.need(q == 0, event_key, "Сохранено неподтвержденное право по положительной позиции", terms.status)
            continue
        old.need(sid not in expected, event_key, "Повтор строки начисления")
        expected[sid] = {"security_id": sid, "origin": request["date"], "planned": terms.planned,
                         "amount_micro": q * terms.per_share_micro}
    recorded = {row["security_id"]: row for row in income["earned"]}
    old.need(recorded == expected, key + "/earned", "Записанное начисление расходится с исходными правами и остатком")


def _check_price_sources(request, prices, market, key):
    # Проверка номинала и календарной строки из записи, без исполнения заявок
    module = api.load("close_terms", "r58/results/sol_4/adapter.py")
    old = api.legacy()
    used = market["prices_cents"]
    ordered = {r["security_id"] for r in request["orders"]}
    old.need(used.keys() == request["account"]["stock"].keys() | ordered,
             key + "/prices_cents", "Использованы чужие или пропущены нужные отметки")
    for name, ids in (("closes", used.keys()), ("execution", ordered)):
        raw = {r["security_id"]: r for r in prices[name]}
        for sid in sorted(ids):
            field = key + "/" + name + "/" + sid
            row = raw.get(sid)
            try:
                cents = module.close_cents(row, field)
            except module.MarketIssue as error:
                raise old.Rejected(error.status, field, error.reason) from error
            old.need(cents == used[sid], field, "Цена в записи расходится с подписанным срезом")
    if invalid := api.bridge().check_release(prices, market, request["date"]):
        first = invalid["issues"][0]
        raise old.Rejected(invalid["status"], first["key"], first["reason"])


def _cash_control(account, advance, key):
    api.legacy().need(account["cash_micro"] == account["nav_micro"] == 100_000 * 1_000_000
                      and not account["stock"] and not account["marks_cents"] and not account["unsettled"]
                      and not any(r["amount_micro"] for r in account["rights"])
                      and all(advance[k] == 0 for k in ("price_micro", "earned_micro", "paid_micro", "cost_micro", "turnover_micro")),
                      key + "/C", "Денежный контроль изменил один из компонентов")


def _audit_one(pins, model, windows, rows, tip):
    """R63 сворачивает записанные проводки, дополнительная проверка связывает их с источником"""
    walker = api.bridge().walker()
    result = walker.verify_journal(model, windows, rows, tip)
    count = result["decisions"] + result["transitions"]
    account = walker.accounting().empty_account(model, windows[0]["signal"])
    accepted = []
    key = f"journal/{model}"
    try:
        for row in (rows if isinstance(rows, list) else [])[:count]:
            when, signal = row["date"], row["signal"]
            answer, request = row["response"], row["request"]
            key = f"journal/{model}/{when}"
            if row["kind"] == "decision":
                api.validate_signal(pins, signal, answer.get("source"))
            else:
                original = api.validate_inputs(pins, signal, when, answer.get("source"))
                actions, prices = _checked_joint(request, answer, original, key)
                _check_right_sources(request, actions, answer["income"], key)
                _check_price_sources(request, prices, answer["market"], key)
                end = answer["advance"]["account"]
                if model == "C":
                    _cash_control(end, answer["advance"], key)
                account = end
            accepted.append(row)
    except api.legacy().Rejected as error:
        return {**error.answer, "accepted": accepted, "account": account, "complete": False}
    except (TypeError, KeyError, ValueError, ArithmeticError) as error:
        return {**api.bridge().refusal("STOP", key, f"Неверная запись: {error}"),
                "accepted": accepted, "account": account, "complete": False}
    if result["status"] != "OK":
        return {**result, "accepted": accepted, "complete": False}
    status = result["walk_status"]
    issues = rows[-1]["issues"] if status != "OK" else []
    return {"status": status, "issues": issues, "accepted": accepted, "account": account,
            "complete": status == "OK" and (result["decisions"], result["transitions"]) == (12, 252)}


def _verify_two_bound(pins, model, windows, left, left_tip, right, right_tip):
    old = api.legacy()
    core = api.bridge().walker().accounting()
    try:
        api.validate_calendar(model, windows, pins)
    except old.Rejected as error:
        return {**error.answer, "last_common": None, "account": None}
    a = _audit_one(pins, model, windows, left, left_tip)
    b = _audit_one(pins, model, windows, right, right_tip)
    account = core.empty_account(model, windows[0]["signal"])
    common = 0
    states = {k: {"status": v["status"], "complete": v["complete"], "accepted": len(v["accepted"])}
              for k, v in (("nominal", a), ("zero", b))}

    def summary(answer):
        return {**answer, "model": model, "common_records": common, "last_common": account["date"],
                "account": deepcopy(account), "paths": states}

    for l, r in zip(a["accepted"], b["accepted"]):
        fields = ("kind", "date", "signal", "request", "response", "packet")
        if any(l.get(k) != r.get(k) for k in fields):
            return summary(api.bridge().refusal("STOP", f"compare/{model}/{l['date']}", "Разошлись записанные входы или проводки"))
        common += 1
        if l["kind"] == "session":
            account = l["response"]["advance"]["account"]
    for name, path in sorted((("nominal", a), ("zero", b)), key=lambda entry: len(entry[1]["accepted"])):
        if not path["complete"]:
            issues = path["issues"] or [{"key": f"journal/{model}/{name}/end", "reason": "Неполный журнал"}]
            return summary({"status": path["status"] if path["status"] != "OK" else "UNKNOWN",
                            "path": name, "issues": issues})
    return summary({"status": "OK", "issues": [], "nominal_sha256": left_tip, "zero_sha256": right_tip})
