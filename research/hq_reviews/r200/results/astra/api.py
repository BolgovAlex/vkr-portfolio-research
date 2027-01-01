"""Рейтинг, целые цели и сокращение покупок на одном срезе TEST"""

from fractions import Fraction as Q

from r200 import feed


def _number(raw, signed=False):
    x = Q(raw)
    text = format(x, ".3f").rstrip("0").rstrip(".")
    if x and text in ("0", "-0"):
        text = format(x, ".3g")
    return ("+" if signed and x > 0 else "") + text.replace(".", ",")


def _facts(state, view):
    model, phase = view["model"], view["phase"]
    feed.require(model == state["model"] and model in feed.MODELS, "метод")
    feed.require(phase == feed.previous.stage(state), "этап")
    choice = state["choices"][model]
    method = view["selection"]["methods"][model]
    feed.require(choice["selected"] == method["selected"], "выбор")
    names = method["selected"]
    data = method["rows"]
    feed.require(all(data[k]["target"] == choice["target"][k] for k in names), "цель")
    facts = {
        "model": model,
        "phase": phase,
        "ranking": choice["ranking"],
        "selected": names.copy(),
        "boundary": method["boundary"].copy(),
        "score_bp": {k: v["score_bp"] for k, v in data.items() if v["rank"] is not None},
        "negative": method["negative_names"].copy(),
        "negative_value": method["negative_value"],
        "zero_target": [k for k in names if not data[k]["target"]],
        "equity": method["equity"],
        "target": choice["target"].copy(),
        "planned": {k: v[0] for k, v in choice["ticket"]["buys"].items()},
    }
    if phase == "plan":
        return facts

    protection = view.get("protection")
    feed.require(protection is not None, "нет проверки покупок", "UNKNOWN")
    feed.require(protection["initial"] == state["sales"]["guard"]["buys"], "очередь")
    queue = {k: v[0] for k, v in protection["initial"].items()}
    facts.update(queue=queue, protection=protection["status"], radius_bp=protection["radius_bp"])
    if protection["status"] == "PASS":
        safe = protection["buys"]
        feed.require(safe.keys() <= queue.keys() and all(0 < n <= queue[k] for k, n in safe.items()),
                     "покупки с защитой")
        facts["protected"] = safe.copy()
        facts["removed"] = {k: n - safe.get(k, 0) for k, n in queue.items() if n > safe.get(k, 0)}
    else:
        feed.require(protection["status"] == "STOP" and protection["ticket"] is None, "запрет")
        facts.update(protected=None, removed=None, reason=protection["reason"])
    if phase in ("buys", "close"):
        fills = state["buys"]["buys"]
        feed.exact(fills, queue)
        facts["confirmed"] = {k: feed.integer(v["qty"]) for k, v in fills.items()}
        feed.require(all(n <= queue[k] for k, n in facts["confirmed"].items()), "исполнение")
    return facts


def _explain(f):
    ranking = "прогнозу бустинга" if f["ranking"] == "B" else "среднему изменению за 60 шагов"
    allocation = (
        "У Марковица доля каждой выбранной бумаги до округления составляет от 8,5% до 9%"
        if f["model"] == "M" else "Келли выделяет одинаковую сумму на каждый выпуск"
    )
    summary = (f"Выбраны первые {len(f['selected'])} бумаг по {ranking}. "
               f"{allocation}. Количество акций округляется вниз")
    notes = ["Оценка задает порядок и не гарантирует доходность"]
    if f["negative"]:
        notes.append("Отрицательная оценка не исключает бумагу из отбора")
    if f["zero_target"]:
        notes.append("В целевую сумму не помещается целая акция у " + ", ".join(f["zero_target"]))
    if f["phase"] == "plan":
        notes.append("Цель - желаемый остаток. План заявок учитывает текущие позиции и доступные деньги")
    elif f["protected"] is None:
        notes.append("Защищенной очереди нет. Лимиты нарушены даже без покупок")
    else:
        radius = _number(Q(f["radius_bp"], 100))
        count = len(f["removed"])
        change = f"сокращает {count} из {len(f['queue'])} заявок" if count else "сохраняет очередь"
        notes.append(f"Проверка лимитов при ±{radius}% {change} без смены целей")
    if "confirmed" in f:
        notes.append("Факт покупки показан отдельно от предложения защиты")
    return summary, ". ".join(notes)


def _table(state, view, f):
    items = view["selection"]["methods"][f["model"]]["rows"]
    ordered = sorted(items, key=lambda k: (items[k]["rank"] is None, items[k]["rank"], k))
    columns = ["Бумага", "Место", "Оценка, б.п.", "Цель, шт."]
    if f["phase"] == "plan":
        columns += ["Было, шт.", "Продать, шт.", "Купить, шт."]
    elif f["phase"] == "sales":
        columns += ["Есть, шт.", "Очередь, шт.", "С защитой, шт."]
    else:
        columns += ["Очередь, шт.", "С защитой, шт.", "Куплено, шт."]

    rows = []
    for k in ordered:
        item = items[k]
        rank = item["rank"]
        row = [
            k, str(rank) if rank is not None else "Вне списка",
            _number(item["score_bp"], True) if rank is not None else "Нет оценки",
            str(item["target"]),
        ]
        if f["phase"] in ("plan", "sales"):
            row.append(str(view["account"]["holdings"].get(k, 0)))
        if f["phase"] == "plan":
            sales = state["choices"][f["model"]]["ticket"]["sells"]
            row.extend([str(-sales[k][0]) if k in sales else "0", str(f["planned"].get(k, 0))])
        else:
            row.append(str(f["queue"].get(k, 0)))
            row.append("Запрет" if f["protected"] is None else str(f["protected"].get(k, 0)))
            if "confirmed" in f:
                row.append(str(f["confirmed"].get(k, "нет заявки")))
        rows.append(row)
    return columns, rows


def panel(state, view):
    """Только сведения выбранного метода к текущему этапу"""
    try:
        f = _facts(state, view)
        edge = f["boundary"]
        summary, note = _explain(f)
        columns, rows = _table(state, view, f)
        gap = edge["gap_bp"]
        equity_pct = Q(100 * f["equity"], view["limits"]["signal"]["nav"])
    except KeyError:
        raise ValueError("UNKNOWN нет поля раздела") from None
    if gap is not None and Q(gap) == 0:
        note += ". При равенстве оценок порядок определяется именем выпуска"
    return feed.validate_panel({
        "status": "PASS",
        "title": "Почему эти бумаги",
        "summary": summary,
        "metrics": [
            ["Последняя в отборе", edge["last_in"]],
            ["Первая за границей", edge["first_out"] or "Нет других бумаг"],
            ["Разрыв оценок, б.п.", _number(gap) if gap is not None else "Нет пары"],
            ["Доля акций в цели", _number(equity_pct) + "%"],
        ],
        "columns": columns, "rows": rows, "note": note, "facts": f,
    })


def _totals(rows):
    keys = ("removed_qty", "removed_mark", "price_full", "price_guard", "price_delta",
            "fee_saved", "slippage_saved", "net_delta")
    return {"count": len(rows), **{k: sum(row[k] for row in rows) for k in keys}}


def _comparison(full, guard):
    """Только для двух полностью закрытых примеров с одним сигналом и продажами"""
    a, left, f = full
    b, right, g = guard
    feed.require(a["sales"] == b["sales"] and a["book"] == b["book"], "исходный счет")
    feed.require(a["close"]["reply"]["data"] == b["close"]["reply"]["data"]
                 and a["close"]["payments"] == b["close"]["payments"], "закрытие")
    feed.require(left["protection"] == right["protection"] and f["score_bp"] == g["score_bp"]
                 and f["target"] == g["target"], "сигнал")
    feed.require(f["confirmed"] == f["queue"] and g["protected"] is not None
                 and {k: n for k, n in g["confirmed"].items() if n} == g["protected"], "количества")

    rows = {}
    base = left["cost"]["rows"]
    protected = right["cost"]["rows"]
    feed.exact(protected, base)
    for k, old in base.items():
        new = protected[k]
        if not (old["held"] or new["held"]):
            continue
        feed.require(old["mark"] == new["mark"] and old["closing"] == new["closing"], "отметки")
        removed = old["held"] - new["held"]
        feed.require(removed == g["removed"].get(k, 0), "сокращение")
        score = Q(f["score_bp"][k])
        change = (old["closing"] - old["mark"]) * feed.CENT
        price_delta = -removed * change
        fee_saved = old["fees"] - new["fees"]
        slippage_saved = old["slippage"] - new["slippage"]
        net_delta = price_delta + fee_saved + slippage_saved
        feed.require(price_delta == old["fill_effect"] - new["fill_effect"]
                     and net_delta == old["gap"] - new["gap"], "вклад выпуска")
        rows[k] = {
            "sign": "positive" if score > 0 else "negative" if score < 0 else "zero",
            "full": old["held"], "guard": new["held"],
            "removed_qty": removed, "removed_mark": removed * old["mark"] * feed.CENT,
            "price_full": old["held"] * change, "price_guard": new["held"] * change,
            "price_delta": price_delta, "fee_saved": fee_saved, "slippage_saved": slippage_saved,
            "net_delta": net_delta,
        }
    totals = _totals(list(rows.values()))
    feed.require(totals["net_delta"] == right["account"]["nav"] - left["account"]["nav"],
                 "разность капитала")
    return {
        "total": totals,
        "changed": _totals([v for v in rows.values() if v["removed_qty"]]),
        "unchanged": _totals([v for v in rows.values() if not v["removed_qty"]]),
        "by_sign": {
            sign: _totals([v for v in rows.values() if v["sign"] == sign])
            for sign in ("positive", "zero", "negative")
        },
        "rows": rows,
    }


def study():
    cases, closed = {}, {}
    for key, state, view in feed.cases():
        p = panel(state, view)
        cases[key] = {"status": p["status"], "facts": p["facts"]}
        if view["phase"] == "close" and key.split("/")[1] in ("full", "guard"):
            closed[key] = state, view, p["facts"]
    comparison = {
        m: _comparison(closed[m + "/full/close"], closed[m + "/guard/close"])
        for m in feed.MODELS
    }
    return {"cases": cases, "comparison": comparison}
