"""Денежный календарь текущего этапа учебного счета"""

from r200 import feed


PREVIOUS = {"plan": None, "sales": "signal", "buys": "sales", "close": "buys"}
BALANCE = ("cash", "equity", "claims", "nav")


def _need(data, key):
    feed.require(data is not None, "нет данных счета", "UNKNOWN")
    feed.require(type(data) is dict, "формат данных счета")
    value = data.get(key)
    feed.require(value is not None, "нет данных текущего этапа", "UNKNOWN")
    return value


def _usd(amount, signed=False, unit=False):
    whole, micro = divmod(abs(amount), feed.USD)
    decimals = f"{micro:06d}".rstrip("0").ljust(2, "0")
    prefix = "-" if amount < 0 else "+" if signed and amount > 0 else ""
    return f"{prefix}{whole},{decimals}" + (" USD" if unit else "")


def _facts(state, view):
    phase = _need(view, "phase")
    feed.require(phase in PREVIOUS, "этап денег")
    account = _need(view, "account")
    wallet = _need(view, "wallet")
    book = _need(state, "book")
    start = _need(book, "cash")
    step = _need(account, "step")
    cash = _need(account, "cash")
    equity = _need(account, "equity")
    claims = _need(account, "claims_total")
    nav = _need(account, "nav")
    reserve = _need(wallet, "reserved")
    free = _need(wallet, "free")
    credited = _need(wallet, "credited") if phase == "close" else 0
    spent = None
    if phase in ("buys", "close"):
        fills = _need(_need(state, "buys"), "buys")
        spent = -sum(_need(line, "net") for line in fills.values())
    sale_pending = _need(wallet, "sale_pending") if phase != "plan" else None
    earned = _need(wallet, "dividend_pending") if phase == "close" else None
    open_claims = {}
    paid_claims = {}
    for key, row in _need(wallet, "rows").items():
        status = _need(row, "status")
        feed.require(status == "PENDING" or (phase == "close" and status == "PAID"), "этап выплаты")
        target = open_claims if status == "PENDING" else paid_claims
        target[key] = _need(row, "amount")

    feed.require(
        step == _need(book, "step")
        and cash == _need(wallet, "available") == start - (spent or 0) + credited
        and 0 <= reserve <= cash
        and free == cash - reserve
        and (spent is None or (spent >= 0 and reserve == 0))
        and claims == sum(open_claims.values())
        and credited == sum(paid_claims.values())
        and nav == cash + equity + claims,
        "денежный баланс",
    )

    protected_status = protected_reserve = protected_free = release = None
    if phase == "sales":
        protection = view.get("protection")
        protected_status = "UNKNOWN" if protection is None else _need(protection, "status")
        feed.require(protected_status in ("PASS", "STOP", "UNKNOWN"), "статус защиты")
        if protected_status == "PASS":
            protected_reserve = _need(protection, "reserve")
            protected_free = _need(protection, "free")
            feed.require(
                0 <= protected_reserve <= reserve and protected_free == cash - protected_reserve,
                "резерв защиты",
            )
            release = reserve - protected_reserve

    change = None
    if PREVIOUS[phase] is not None:
        before = _need(_need(view, "limits"), PREVIOUS[phase])
        previous_nav = _need(before, "nav")
        previous_equity = _need(before, "equity")
        previous_cash = cash - credited if phase == "close" else start
        previous_claims = previous_nav - previous_equity - previous_cash
        change = {
            "cash": cash - previous_cash,
            "equity": equity - previous_equity,
            "claims": claims - previous_claims,
            "nav": nav - previous_nav,
        }

    return {
        "phase": phase,
        "step": step,
        "cash_initial": start,
        "cash": cash,
        "reserve": reserve,
        "free": free,
        "protection_status": protected_status,
        "protected_reserve": protected_reserve,
        "protected_free": protected_free,
        "reserve_released_by_protection": release,
        "spent": spent,
        "sale_pending": sale_pending,
        "credited": credited,
        "earned": earned,
        "claims": claims,
        "open_claims": open_claims,
        "paid_claims": paid_claims,
        "equity": equity,
        "nav": nav,
        "change": change,
    }


def _rows(facts):
    phase, step = facts["phase"], facts["step"]
    rows = [[f"Начало шага {step}", "Исходная касса", _usd(facts["cash_initial"]), "В кассе"]]
    if phase in ("plan", "sales"):
        rows.append(["До покупок", "Резерв исходной очереди", _usd(facts["reserve"]), "По лимитам"])
        if facts["protected_reserve"] is not None:
            rows.extend([
                ["До покупок", "Остаток без защиты", _usd(facts["free"]), "После исходного резерва"],
                ["До покупок", "Резерв с защитой", _usd(facts["protected_reserve"]), "По лимитам"],
                ["До покупок", "Снижение резерва", _usd(facts["reserve_released_by_protection"]),
                 "Разница резервов"],
            ])
    if facts["sale_pending"] is not None and facts["sale_pending"] > 0:
        rows.append(["После продаж", "Чистая выручка этого шага", _usd(facts["sale_pending"]), "К расчету"])
    if facts["spent"]:
        rows.append(["После покупок", "Оплата с комиссией", _usd(-facts["spent"]), "Учтено в кассе"])

    for claims, paid in ((facts["paid_claims"], True), (facts["open_claims"], False)):
        ordered = sorted(claims.items(), key=lambda row: (int(row[0].split("/", 1)[0]), row[0]))
        for key, amount in ordered:
            origin, kind, name = key.split("/")
            label = "Дивиденды" if kind == "D" else "Выручка за продажу"
            when = f"Зачислено при закрытии шага {step}" if paid else "Срок зачисления неизвестен"
            rows.append([f"Шаг {origin}", f"{label} {name}", _usd(amount), when])
    return rows


def _summary(facts):
    phase = facts["phase"]
    if phase == "plan":
        return "Резерв рассчитан по плану. Очередь покупок уточняется после ответа на продажи"
    nav = _usd(facts["change"]["nav"], signed=True, unit=True)
    if phase == "sales":
        text = f"После продаж изменение капитала составило {nav}"
        if facts["protection_status"] == "STOP":
            return f"{text}. Защищенная очередь недоступна, лимит нарушается уже при пустой покупке"
        if facts["protection_status"] == "UNKNOWN":
            return f"{text}. Данных для защищенного резерва пока недостаточно"
        return f"{text}. Остатки рассчитаны для каждого из двух резервов отдельно"
    if phase == "buys":
        if not facts["spent"]:
            return "Покупки завершены без списания"
        return f"Изменение капитала от покупок по отметкам сигнала составило {nav}"
    change = f"Переоценка и новые права изменили капитал на {nav}"
    if facts["credited"]:
        credited = _usd(facts["credited"], unit=True)
        return f"При закрытии зачислено {credited}. {change}"
    return change


def panel(state, view):
    """Показывает кассу, резервы и подтвержденные деньги одного среза"""
    facts = _facts(state, view)
    metrics = [
        ["Касса сейчас", _usd(facts["cash"], unit=True)],
        ["Открытые требования", _usd(facts["claims"], unit=True)],
        ["Капитал", _usd(facts["nav"], unit=True)],
    ]
    if facts["protected_free"] is not None:
        metrics.insert(1, ["Остаток с защитой", _usd(facts["protected_free"], unit=True)])
    elif facts["phase"] in ("plan", "sales"):
        metrics.insert(1, ["После исходного резерва", _usd(facts["free"], unit=True)])
    return feed.validate_panel(dict(
        status=facts["protection_status"] or "PASS",
        title="Деньги на счете",
        summary=_summary(facts),
        metrics=metrics,
        columns=["Этап", "Статья", "Сумма, USD", "Доступность"],
        rows=_rows(facts),
        note="Открытые требования входят в капитал. Свободная касса увеличивается при зачислении",
        facts=facts,
    ))


def _delta(guard, full):
    amounts = {name: guard[name] - full[name] for name in BALANCE}
    feed.require(
        amounts["nav"] == amounts["cash"] + amounts["equity"] + amounts["claims"],
        "разложение разницы капитала",
    )
    return amounts


def _pair(cases, model):
    sales = cases[f"{model}/full/sales"]["facts"]
    full_buy, full_close = (cases[f"{model}/full/{phase}"]["facts"] for phase in ("buys", "close"))
    guard_buy, guard_close = (cases[f"{model}/guard/{phase}"]["facts"] for phase in ("buys", "close"))
    feed.require(sales["protection_status"] == "PASS", "нет защищенной очереди")
    feed.require(
        full_close["open_claims"] == guard_close["open_claims"]
        and full_close["paid_claims"] == guard_close["paid_claims"],
        "сравнение разных выплат",
    )

    schedule = {}
    for mode, reserve, free, buy, close in (
        ("full", sales["reserve"], sales["free"], full_buy, full_close),
        ("guard", sales["protected_reserve"], sales["protected_free"], guard_buy, guard_close),
    ):
        schedule[mode] = {
            "reserve": reserve,
            "free_after_reserve": free,
            "spent": buy["spent"],
            "cash_after_buys": buy["cash"],
            "credited": close["credited"],
            "cash_at_close": close["cash"],
        }
    reserve_delta = schedule["guard"]["reserve"] - schedule["full"]["reserve"]
    spent_delta = guard_buy["spent"] - full_buy["spent"]
    after_buys = _delta(guard_buy, full_buy)
    at_close = _delta(guard_close, full_close)
    feed.require(
        after_buys["cash"] == -spent_delta
        and at_close["cash"] == after_buys["cash"] + guard_close["credited"] - full_close["credited"],
        "разложение разницы кассы",
    )
    return {
        "cash_after_sales": sales["cash"],
        "sale_pending": sales["sale_pending"],
        "schedule": schedule,
        "delta": {
            "reserve": reserve_delta,
            "spent": spent_delta,
            "after_buys": after_buys,
            "at_close": at_close,
        },
    }


def study():
    cases = {}
    closing_inputs = {}
    for key, state, view in feed.cases():
        p = panel(state, view)
        cases[key] = {"status": p["status"], "facts": p["facts"]}
        if view["phase"] == "close":
            model, mode, _ = key.split("/")
            if mode in ("full", "guard"):
                closing_inputs[model, mode] = state["sales"], state["close"]["reply"]["data"]
    for model in feed.MODELS:
        feed.require(
            closing_inputs[model, "full"] == closing_inputs[model, "guard"],
            "несопоставимые продажи или условия закрытия",
        )
    comparison = {
        "sign": "guard_minus_full",
        "scope": "Один шаг TEST, общие продажи, отметки закрытия и платежи",
        "pairs": {model: _pair(cases, model) for model in feed.MODELS},
    }
    return {"cases": cases, "comparison": comparison}
