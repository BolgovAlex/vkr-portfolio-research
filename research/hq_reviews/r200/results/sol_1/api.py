"""Запас до лимитов на одном известном этапе учебного счета"""

from fractions import Fraction

from r200 import feed


BP = 10_000
TOTAL = "TOTAL"


def _number(value, digits, minimum=2, signed=False):
    mode = "+" if signed and value else ""
    whole, decimals = format(value, f"{mode},.{digits}f").split(".")
    decimals = decimals.rstrip("0").ljust(minimum, "0")
    return whole.replace(",", " ") + "," + decimals


def _money(micro):
    return _number(Fraction(micro) / feed.USD, 9, signed=True) + " USD"


def _percent(share, signed=False):
    value = Fraction(share) * 100
    if 0 < abs(value) < Fraction(1, 10_000):
        return "Менее 0,0001 %" if value > 0 else "Отрицательное, менее 0,0001 % по модулю"
    return _number(value, 4, signed=signed) + " %"


def _stress(equity, positions, total_margin):
    loads = {
        name: (row["margin10_x10"], equity + 8 * row["value"])
        for name, row in positions.items()
    }
    loads[TOTAL] = total_margin, 2 * equity
    margins = {
        name: Fraction(BP * margin - feed.RADIUS * load, 10 * BP)
        for name, (margin, load) in loads.items()
    }
    roots = {name: Fraction(BP * margin, load) for name, (margin, load) in loads.items() if load}
    cutoff = min(roots.values(), default=None)
    maximum = BP - 1 if cutoff is None else min(BP - 1, cutoff // 1)
    total = margins.pop(TOTAL)
    return {
        "radius_bp": feed.RADIUS,
        "ok": total >= 0 and all(margin >= 0 for margin in margins.values()),
        "margin80": str(total),
        "breach80": total < 0,
        "touch80": total == 0,
        "breach10": [name for name, margin in margins.items() if margin < 0],
        "touch10": [name for name, margin in margins.items() if margin == 0],
        "cutoff_bp": str(cutoff) if cutoff is not None else None,
        "max_integer_bp": maximum if maximum >= 0 else None,
        "limiting": [name for name, root in roots.items() if root == cutoff],
    }, margins


def _reprice(state, account, now):
    signal_marks = state["book"]["history"][-1]["marks"]
    moves = {
        name: Fraction(account["marks"][name] - signal_marks[name], signal_marks[name])
        for name in sorted(account["holdings"])
    }
    outside = [name for name, move in moves.items() if abs(move) * BP > feed.RADIUS]
    before = now["before_repricing"]
    return {
        "moves": {name: str(move) for name, move in moves.items()},
        "out_of_range": outside,
        "within_radius": not outside if moves else None,
        "nav_delta": now["repricing"],
        "margin10_delta_x10": now["margin10_x10"] - before["margin10_x10"],
        "margin80_delta_x10": now["margin80_x10"] - before["margin80_x10"],
    }


def _risk_note(stress):
    edge = stress["max_integer_bp"]
    if edge is None:
        radius = "При текущих ценах допустимого радиуса нет"
    elif edge == BP - 1:
        radius = "Запас покрывает весь расчетный диапазон радиусов"
    else:
        limiting = ", ".join("доля всех акций" if k == TOTAL else k for k in stress["limiting"])
        radius = f"Допустимый радиус в целых б.п. до {edge} включительно, ограничивают {limiting}"
    return f"{radius}, запас до 80% при ±1% {_money(stress['margin80'])}"


def panel(state, view):
    """Показать текущие остатки, расчетный стресс и известную переоценку"""
    phase = view["phase"]
    feed.require(
        phase == feed.previous.stage(state) and view["model"] == state["model"],
        "разные этапы отчета",
    )
    now = view["limits"]["signal" if phase == "plan" else phase]
    account = view["account"]
    nav, equity = now["nav"], now["equity"]
    positions = {}
    for name in sorted(account["holdings"]):
        qty, mark = account["holdings"][name], account["marks"][name]
        value = qty * mark * feed.CENT
        positions[name] = {
            "qty": qty, "mark": mark, "value": value,
            "share": str(Fraction(value, nav)), "margin10_x10": nav - 10 * value,
        }

    stress, stressed_issues = _stress(equity, positions, now["margin80_x10"])
    touch10 = [name for name, row in positions.items() if row["margin10_x10"] == 0]
    touch80 = now["margin80_x10"] == 0
    breach = bool(now["breach10"] or now["breach80"])
    if breach:
        summary = "Текущие доли превышают лимит"
    elif touch10 or touch80:
        summary = "Текущие доли точно касаются лимита"
    else:
        summary = "Текущие доли в пределах лимитов"
    status = "STOP" if breach else "PASS"

    proposal = None
    if phase != "plan":
        protection = view["protection"]
        feed.require(protection is not None, "нет проверки очереди", "UNKNOWN")
        proposal = {
            "status": protection["status"], "radius_bp": protection["radius_bp"],
            "initial_ok": protection["deposit"] == 0,
        }
        if phase == "sales":
            if proposal["status"] == "STOP":
                status = "STOP"
                summary += ", даже без покупок нарушается гарантия при ±1%"
            elif proposal["initial_ok"]:
                summary += ", гарантия ±1% действует для всей исходной очереди"
            else:
                summary += ", гарантия ±1% действует для сокращенной очереди"

    note = _risk_note(stress)
    repricing = None
    if phase == "buys":
        summary += ", фактические остатки выдерживают ±1%" if stress["ok"] else ", при ±1% возможен выход за лимит"
    elif phase == "close":
        repricing = _reprice(state, account, now)
        if not repricing["moves"]:
            summary += ", к закрытию на счете нет акций"
        elif repricing["within_radius"]:
            summary += ", все движения цен удержанных акций в пределах ±1%"
        else:
            outside, held = len(repricing["out_of_range"]), len(repricing["moves"])
            summary += f", за пределами ±1% оказались {outside} из {held} движений цен"
        note += ", этот запас считается уже от новых цен"

    columns = ["Выпуск", "Акции", "Доля", "Запас до 10%", "Запас при ±1%", "Состояние"]
    if repricing is not None:
        columns.append("Изменение цены")
    rows = []
    for name in sorted(positions, key=lambda k: (-positions[k]["value"], k)):
        row = positions[name]
        margin = Fraction(row["margin10_x10"], 10)
        label = "Превышение" if margin < 0 else "Касание" if margin == 0 else "В пределах"
        cells = [name, str(row["qty"]), _percent(row["share"]), _money(margin),
                 _money(stressed_issues[name]), label]
        if repricing is not None:
            cells.append(_percent(repricing["moves"][name], signed=True))
        rows.append(cells)
        row["stress_margin10"] = str(stressed_issues[name])

    largest = now["largest"]
    largest_share = _percent(positions[largest[0]]["share"]) if largest else "Нет акций"
    return feed.validate_panel(dict(
        status=status,
        title="Запас до лимитов",
        summary=summary,
        metrics=[
            ["Доля акций", _percent(Fraction(equity, nav))],
            ["Запас до 80%", _money(Fraction(now["margin80_x10"], 10))],
            ["Наибольшая доля выпуска", largest_share],
            ["Запас до 10%", _money(Fraction(now["margin10_x10"], 10)) if largest else "Нет акций"],
        ],
        columns=columns if rows else [],
        rows=rows,
        note=note,
        facts=dict(
            phase=phase, nav=nav, equity=equity, largest=largest.copy(), positions=positions,
            margin10_x10=now["margin10_x10"], margin80_x10=now["margin80_x10"],
            breach10=now["breach10"].copy(), breach80=now["breach80"], touch10=touch10, touch80=touch80,
            stress=stress, protection=proposal, repricing=repricing,
        ),
    ))


def _compare(reference, guarded):
    old, new = reference["positions"], guarded["positions"]
    feed.require(all(old[k]["mark"] == new[k]["mark"] for k in old.keys() & new.keys()), "отметки пары")
    first = next(iter(reference["largest"]), None)
    old_value = old[first]["value"] if first else 0
    kept_value = new[first]["value"] if first in new else 0
    new_value = new[guarded["largest"][0]]["value"] if guarded["largest"] else 0

    quantity = 10 * (old_value - kept_value)
    capital = guarded["nav"] - reference["nav"]
    leader = 10 * (kept_value - new_value)
    delta = guarded["margin10_x10"] - reference["margin10_x10"]
    feed.require(quantity + capital + leader == delta, "разложение запаса")
    result = dict(
        reference_leader=first, guarded_leaders=guarded["largest"],
        quantity_x10=quantity, capital_x10=capital, leader_x10=leader, margin10_delta_x10=delta,
        margin80_delta_x10=guarded["margin80_x10"] - reference["margin80_x10"],
        reference_stress_ok=reference["stress"]["ok"], guarded_stress_ok=guarded["stress"]["ok"],
    )
    if reference["phase"] == "close":
        result["observed_within_radius"] = {
            "reference": reference["repricing"]["within_radius"],
            "guarded": guarded["repricing"]["within_radius"],
        }
    return result


def study():
    """Сравнить завершенные пары отдельно от экрана текущего этапа"""
    cases = {}
    for key, state, view in feed.cases():
        result = panel(state, view)
        cases[key] = {field: result[field] for field in ("status", "facts")}
    comparison = {
        model: {
            stage: _compare(cases[f"{model}/full/{stage}"]["facts"], cases[f"{model}/guard/{stage}"]["facts"])
            for stage in ("buys", "close")
        }
        for model in feed.MODELS
    }
    return {"cases": cases, "comparison": comparison}
