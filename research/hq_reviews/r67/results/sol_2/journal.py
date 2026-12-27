from copy import deepcopy

import adapter


def verify_journal(model, windows, records, tip, *, baseline=False):
    """Повторно сворачивает книги и проверяет специальные ключи по отдельному примеру"""
    bridge = adapter.base()
    walker = bridge.walker()
    checked = walker.verify_journal(model, windows, records, tip)
    if checked["status"] != "OK":
        return checked
    expected = adapter.case().Example()
    dependencies = []
    account = walker.accounting().empty_account(model, windows[0]["signal"])
    accepted_tip = walker.GENESIS
    decisions = transitions = 0
    try:
        for row in records:
            day, signal = row["date"], row["signal"]
            answer, request = row["response"], row["request"]
            key = f"journal/{model}/{day}"
            if row["kind"] == "decision":
                decision = adapter.pinned("decision")({"op": "decision", **request, **expected.at_signal(signal)})
                adapter.need(decision == answer, key + "/decision", "Сохраненное решение расходится с повтором")
                decisions += 1
                accepted_tip = row["sha256"]
                continue
            if row["kind"] != "session":
                continue
            pair = expected.cases.get(day) if not baseline else None
            if pair is None:
                adapter.need("joint" not in answer, key + "/joint", "Совместное событие вне списка дат")
                actions, prices = expected.session(signal, day)
            else:
                actions, prices, dependency = replay_joint(expected, request, answer, key)
            replay = replay_session(expected.days, request, answer, actions, prices, key)
            if pair is not None:
                adapter.check_joint_output(answer["joint"], answer["income"], answer["market"], replay, request["account"])
                dependencies.append(dependency)
            account = replay["account"]
            accepted_tip = row["sha256"]
            transitions += 1
    except adapter.Rejected as error:
        return {**walker.state(model, account, decisions, transitions, accepted_tip, **error.answer),
                "complete": False, "dependencies": dependencies}
    complete = (windows == expected.windows and checked["walk_status"] == "OK"
                and checked["decisions"] == 12 and checked["transitions"] == len(expected.days))
    return {**checked, "complete": complete, "dependencies": dependencies}


def replay_joint(expected, request, answer, key):
    joint = answer.get("joint")
    adapter.need(isinstance(joint, dict), key + "/joint", "Пропущено обязательное совместное событие")
    actions, prices, pair = expected.inputs(request["signal"], request["date"])
    adapter.need(joint.get("pair") == pair, key + "/pair", "Зафиксирован другой исходный ключ или изменение")
    dependency = adapter.dependency_for(request, pair)
    adapter.need(joint.get("dependency") == dependency, key + "/dependency", "Учетная зависимость расходится с остатком")
    sides = {}
    for side, source in (("actions", actions), ("prices", prices)):
        wanted = adapter.wanted_slice(side, source, pair, dependency["quantity"])
        adapter.check_confirmation(joint.get(side), wanted, dependency, key + "/" + side)
        sides[side] = wanted
    return sides["actions"], sides["prices"], dependency


def replay_session(days, request, answer, actions, prices, key):
    start = {k: request[k] for k in ("model", "signal", "date", "account")}
    start["days"] = days
    income = adapter.pinned("rights")({"op": "rights", **start, **actions})
    adapter.need(income == answer["income"], key + "/rights", "В журнале и источнике расходятся права или выплаты")
    orders = request["orders"]
    market = adapter.pinned("close")({"op": "close", **start, "orders": orders, **prices})
    adapter.need(market == answer["market"], key + "/close", "В журнале и источнике расходится закрытие")
    replay = adapter.process({"op": "advance", **start, "orders": orders, "income": income, "market": market})
    adapter.need(replay == answer["advance"], key + "/advance", "Повторная свертка не совпала с журналом")
    return replay


def verify_two(model, windows, left, left_tip, right, right_tip):
    """Проверяет полноту каждой копии до сравнения двух нулевых сдвигов"""
    results = [verify_journal(model, windows, rows, pin) for rows, pin in ((left, left_tip), (right, right_tip))]
    for label, result in zip(("nominal", "zero"), results, strict=True):
        if result["status"] != "OK":
            return {"status": result["status"], "path": label, "issues": result["issues"],
                    "last_common": result["last_common"]}
        if not result["complete"]:
            return {**adapter.base().refusal("STOP", f"{label}/journal/schedule", "Неполная годовая сетка"),
                    "path": label}
    for a, b in zip(left, right, strict=True):
        # Номер и хеши уже проверены по каждой цепочке, здесь сравниваются проводки и источники
        names = {"kind", "model", "signal", "date", "request", "response", "packet"}
        if any(a.get(k) != b.get(k) for k in names):
            return adapter.base().refusal("STOP", f"compare/{model}/{a['date']}", "Разошлись записи двух полных журналов")
    return {"status": "OK", "issues": [], "records_per_path": len(left), "decisions": results[0]["decisions"],
            "transitions": results[0]["transitions"], "last_common": results[0]["last_common"],
            "nominal_sha256": left_tip, "zero_sha256": right_tip}


def rehash(rows):
    """Создает согласованную цепочку копий для отрицательных искусственных тестов"""
    rebuilt = deepcopy(rows)
    walker = adapter.base().walker()
    tip = walker.GENESIS
    for i, row in enumerate(rebuilt, 1):
        row.pop("sha256", None)
        row["sequence"] = i
        row["previous_sha256"] = tip
        tip = walker.digest(row)
        row["sha256"] = tip
    return rebuilt, tip
