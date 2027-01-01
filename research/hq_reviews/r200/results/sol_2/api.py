from r200 import feed


PHASES = ("plan", "sales", "buys", "close")
BALANCE_FIELDS = ("nav", "cash", "claims_total", "equity")


def _usd(value):
    sign = "-" if value < 0 else ""
    units, micros = divmod(abs(value), feed.USD)
    whole = f"{units:,}".replace(",", " ")
    fraction = f"{micros:06d}".rstrip("0").ljust(2, "0")
    return f"{sign}{whole},{fraction} USD"


def _get(obj, key):
    feed.require(type(obj) is dict, "формат среза")
    feed.require(key in obj and obj[key] is not None, "нет поля среза", "UNKNOWN")
    return obj[key]


def _snapshot(state, view):
    phase = _get(view, "phase")
    model = _get(view, "model")
    feed.require(phase in PHASES and model in feed.MODELS and model == _get(state, "model"), "срез")
    done = PHASES.index(phase)
    for i, stage in enumerate(PHASES[1:], 1):
        if i <= done:
            _get(state, stage)
        else:
            feed.require(stage not in state, "граница этапа")
    account = _get(view, "account")
    facts = {key: feed.integer(_get(account, key)) for key in (*BALANCE_FIELDS, "step")}
    holdings = _get(account, "holdings")
    feed.require(type(holdings) is dict, "позиции")
    feed.require(facts["nav"] == facts["cash"] + facts["claims_total"] + facts["equity"], "капитал")
    return account, {**facts, "phase": phase, "model": model, "holdings": dict(holdings)}


def _panel(facts, status, summary, note, columns=(), rows=(), extra=()):
    return feed.validate_panel({
        "status": status,
        "title": "Следующее действие",
        "summary": summary,
        "metrics": [
            ["Капитал", _usd(facts["nav"])],
            ["Свободная касса", _usd(facts["cash"])],
            ["Денежные требования", _usd(facts["claims_total"])],
            *extra,
        ],
        "columns": list(columns) if rows else [],
        "rows": list(rows),
        "note": note,
        "facts": facts,
    })


def _plan_panel(state, facts):
    sells = feed.engine.requested(state)
    pending = [
        {"name": name, "side": "sell", "quantity": -qty, "limit_cents": limit}
        for name, (qty, limit) in sorted(sells.items())
    ]
    rows = [[p["name"], "Продажа", str(p["quantity"]), _usd(p["limit_cents"] * feed.CENT)] for p in pending]
    return _panel(
        {**facts, "next_action": "sales", "pending": pending},
        "PASS",
        "Подтвердите продажи по каждой строке" if rows else "Перейдите к проверке покупок, заявок на продажу нет",
        "Укажите исполненные количества и цены. При отказе явно укажите нулевое количество"
        if rows else "Этап продаж можно завершить с пустым списком подтверждений",
        ("Выпуск", "Направление", "Акции", "Лимит"), rows,
    )


def _sales_panel(state, view, facts):
    protection = view.get("protection")
    if protection is None:
        return _panel(
            {**facts, "next_action": None, "pending": []}, "UNKNOWN",
            "Пока нет проверки защищенной очереди покупок",
            "Покупки можно подтвердить после проверки допустимого пакета",
        )
    status = _get(protection, "status")
    feed.require(status in ("PASS", "STOP", "UNKNOWN"), "результат защиты")
    facts = {**facts, "protection_status": status}
    if status != "PASS":
        feed.require(protection.get("ticket") is None, "бланк без допуска")
        known_stop = status == "STOP"
        binding = protection.get("binding") or []
        labels = {"TOTAL": "Все акции", "CASH": "Доступная касса", "NAV": "Капитал"}
        return _panel(
            {**facts, "next_action": None, "pending": [], "binding": list(binding)}, status,
            "Покупки остановлены. Лимиты нарушены даже при пустой очереди"
            if known_stop else "Проверка защищенной очереди еще не завершена",
            "Бланк подтверждения покупок недоступен. Деньги и требования показаны на текущем этапе",
            ("Ограничение",), [[labels.get(name, name)] for name in binding] if known_stop else [],
        )

    original = feed.engine.requested(state)
    ticket = _get(protection, "ticket")
    orders = _get(ticket, "orders")
    template = _get(_get(ticket, "reply"), "data")
    feed.require(orders.keys() <= original.keys() and template.keys() == original.keys(), "очередь")
    pending = []
    rows = []
    reductions = {}
    for name, (old_qty, old_limit) in sorted(original.items()):
        qty, limit = orders.get(name, (0, old_limit))
        feed.require(0 <= qty <= old_qty and limit == old_limit, "границы покупки")
        if qty:
            feed.require(template[name] is None, "преждевременный ответ")
            pending.append({"name": name, "side": "buy", "quantity": qty, "limit_cents": limit})
        else:
            feed.require(template[name] == [0, None], "снятая строка")
        if qty < old_qty:
            reductions[name] = old_qty - qty
        rows.append([name, "Покупка", str(old_qty), str(qty),
                     _usd(limit * feed.CENT), "Подтвердить" if qty else "Снята"])
    radius = feed.integer(_get(protection, "radius_bp"))
    radius_text = f"{radius // 100},{radius % 100:02d}".rstrip("0").rstrip(",")
    reserve = feed.integer(_get(protection, "reserve"))
    free = feed.integer(_get(protection, "free"))
    original_reserve = feed.integer(_get(_get(view, "wallet"), "reserved"))
    feed.require(facts["cash"] == reserve + free, "резерв")
    return _panel(
        {**facts, "next_action": "buys", "pending": pending, "reductions": reductions,
         "radius_bp": radius, "original_reserve": original_reserve, "protected_reserve": reserve,
         "free_after_reserve": free},
        "PASS",
        f"Подтвердите покупки в пределах защищенного пакета при движении цен до ±{radius_text}%"
        if pending else "Продолжите без покупок, защищенная очередь пуста",
        f"После резерва останется {_usd(free)}. Суммы требований в доступную кассу не входят",
        ("Выпуск", "Направление", "Было акций", "Разрешено", "Лимит", "Ответ"), rows,
        [["Резерв с защитой", _usd(reserve)]],
    )


def _spent(state):
    purchases = _get(_get(state, "buys"), "buys")
    return feed.integer(-sum(row["net"] for row in purchases.values()))


def _close_request_panel(state, facts):
    requested = feed.engine.requested(state)
    next_bar = requested["next"]
    credits = sorted(requested["credits"])
    dividends = sorted(requested["dividends"])
    marks = sorted(next_bar["marks"])
    rows = []
    for key in credits:
        step, kind, name = key.split("/")
        label = "Выплата дивидендов" if kind == "D" else "Расчет по продаже"
        rows.append([label, f"{name}, шаг {step}"])
    rows.extend(["Начисление на акцию", name] for name in dividends)
    rows.extend(["Отметка закрытия", name] for name in marks)
    rows.append(["Активный состав", f"Шаг {next_bar['step']}"])
    spent = _spent(state)
    return _panel(
        {**facts, "next_action": "close", "pending": [], "spent": spent,
         "close_inputs": {"credits": credits, "dividends": dividends, "marks": marks,
                          "next_step": next_bar["step"]}},
        "PASS",
        "Для закрытия подтвердите зачисления, укажите новые права, цены и активный состав",
        "Покупки уже учтены по подтвержденным суммам. Итог следующей оценки появится после закрытия",
        ("Сведения", "Выпуск или шаг"), rows, [["Списано за покупки", _usd(spent)]],
    )


def _closed_panel(state, account, facts):
    result = _get(_get(state, "close"), "result")
    saved = _get(result, "book")
    next_step = feed.integer(_get(account, "next_step"))
    feed.require(
        _get(saved, "step") == next_step == facts["step"] + 1
        and _get(saved, "old") == facts["holdings"]
        and _get(saved, "cash") == facts["cash"]
        and sum(_get(saved, "claims").values()) == facts["claims_total"]
        and _get(result, "nav") == facts["nav"]
        and _get(result, "residual") == 0,
        "перенос счета",
    )
    marks = _get(account, "marks")
    rows = [[name, str(qty), _usd(_get(marks, name) * feed.CENT)]
            for name, qty in sorted(facts["holdings"].items())]
    return _panel(
        {**facts, "next_action": "plan", "pending": [], "spent": _spent(state), "next_step": next_step,
         "handoff_verified": True},
        "PASS",
        f"Шаг закрыт. Откройте план шага {next_step} на сохраненном счете",
        "В новый план перейдут показанные позиции, свободная касса и непогашенные требования",
        ("Выпуск", "Акции", "Отметка закрытия"), rows,
    )


def panel(state, view):
    account, facts = _snapshot(state, view)
    phase = facts["phase"]
    if phase == "plan":
        return _plan_panel(state, facts)
    if phase == "sales":
        return _sales_panel(state, view, facts)
    if phase == "buys":
        return _close_request_panel(state, facts)
    return _closed_panel(state, account, facts)


def _stage_comparison(original, protected):
    keys = (*BALANCE_FIELDS, "holdings")
    left = {key: original[key] for key in keys}
    right = {key: protected[key] for key in keys}
    amounts = {key: right[key] - left[key] for key in BALANCE_FIELDS}
    names = sorted(left["holdings"].keys() | right["holdings"].keys())
    shifts = {name: right["holdings"].get(name, 0) - left["holdings"].get(name, 0) for name in names}
    if "spent" in original:
        left["spent"] = original["spent"]
        right["spent"] = protected["spent"]
        amounts["spent"] = right["spent"] - left["spent"]
    return {"original": left, "protected": right, "delta": amounts,
            "holdings_delta": {name: q for name, q in shifts.items() if q}}


def _compare(cases, model):
    key_by_phase = {
        "plan": (f"{model}/plan",) * 2,
        "sales": (f"{model}/full/sales",) * 2,
        "buys": (f"{model}/full/buys", f"{model}/guard/buys"),
        "close": (f"{model}/full/close", f"{model}/guard/close"),
    }
    stages = {
        phase: _stage_comparison(cases[left]["facts"], cases[right]["facts"])
        for phase, (left, right) in key_by_phase.items()
    }
    after = [cases[key]["facts"] for key in key_by_phase["close"]]
    feed.require(after[0]["next_step"] == after[1]["next_step"], "следующий шаг пары")
    return {
        "stages": stages,
        "first_state_difference": next(
            (p for p, r in stages.items() if r["holdings_delta"] or any(r["delta"].values())), None
        ),
        "first_position_difference": next((p for p, r in stages.items() if r["holdings_delta"]), None),
        "first_nav_difference": next((p for p, r in stages.items() if r["delta"]["nav"]), None),
        "next_step": after[0]["next_step"],
        "handoff_verified": all(row["handoff_verified"] for row in after),
    }


def study():
    cases = {}
    for key, state, view in feed.cases():
        section = panel(state, view)
        cases[key] = {"status": section["status"], "facts": section["facts"]}
    return {
        "cases": cases,
        "comparison": {
            "pairs": {model: _compare(cases, model) for model in feed.MODELS},
            "stopped_sales": [key for key, row in cases.items()
                              if row["facts"]["phase"] == "sales" and row["status"] == "STOP"],
        },
    }
