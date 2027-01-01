"""Дивидендные права и зачисления учебного счета R175"""

from r175 import feed

STATE_KEYS = {"cash", "qty", "due", "paid", "fees"}
EVENT_KEYS = {"ex": {"kind", "id", "name", "cents"}, "pay": {"kind", "id"}}


def _nonnegative_int(value):
    return type(value) is int and value >= 0


def _copy_state(state):
    feed.require(isinstance(state, dict) and set(state) == STATE_KEYS, "STATE_FIELDS")
    cash, qty, due, paid, fees = (state[k] for k in ("cash", "qty", "due", "paid", "fees"))
    feed.require(
        _nonnegative_int(cash) and _nonnegative_int(fees)
        and isinstance(qty, dict) and set(qty) == set(feed.NAMES)
        and all(_nonnegative_int(q) for q in qty.values())
        and isinstance(due, dict) and all(_nonnegative_int(value) for value in due.values())
        and isinstance(paid, list),
        "STATE_VALUES",
    )
    keys = [*due, *paid]
    feed.require(
        all(isinstance(key, str) and key for key in keys) and len(keys) == len(set(keys)),
        "STATE_RIGHTS",
    )
    return dict(cash=cash, qty=qty.copy(), due=due.copy(), paid=paid.copy(), fees=fees)


def post(state, event):
    """Начислить право по удержанным акциям или зачислить известное требование"""
    feed.require(isinstance(event, dict), "EVENT")
    kind = event.get("kind")
    feed.require(
        isinstance(kind, str) and kind in EVENT_KEYS and set(event) == EVENT_KEYS[kind],
        "EVENT",
    )
    key = event["id"]
    feed.require(isinstance(key, str) and bool(key), "RIGHT_ID")
    updated = _copy_state(state)
    due, paid = updated["due"], updated["paid"]
    if kind == "ex":
        name, cents = event["name"], event["cents"]
        feed.require(
            isinstance(name, str) and name in updated["qty"] and _nonnegative_int(cents),
            "DIVIDEND",
        )
        feed.require(key not in due and key not in paid, "DUPLICATE_RIGHT")
        due[key] = updated["qty"][name] * cents * feed.CENT
    else:
        feed.require(key not in paid, "DUPLICATE_PAYMENT")
        feed.require(key in due, "UNKNOWN_PAYMENT")
        updated["cash"] += due.pop(key)
        paid.append(key)
    return updated


def _m_capacity(cash, purchases):
    """Ограничение M при общей цене и подтвержденной глубине учебного пакета"""
    feed.require(bool(purchases), "STUDY_ORDER")
    last = purchases[-1]["order"]
    price = last["limit"]
    feed.require(last["name"] == "M", "STUDY_ORDER")
    feed.require(
        all(0 < item["order"]["qty"] <= item["quote"]["size"]
            and item["order"]["limit"] == item["quote"]["price"] == price for item in purchases),
        "STUDY_PRICE",
    )
    nominal = price * feed.CENT
    unit_cost = nominal + nominal // 1_000
    prior_qty = sum(item["order"]["qty"] for item in purchases[:-1])
    return min(last["qty"], max(0, cash // unit_cost - prior_qty))


def _case(k, early, bp):
    sequence = tuple(feed.events(k, early, bp))
    div_a, div_i = (event for _, event in sequence if event["kind"] == "ex")
    second = [event for month, event in sequence if month == 2 and event["kind"] == "trade"]
    before = feed.before_buys(k, early)

    # Сверка одного и того же состояния до и после оплаты только продаж
    late = feed.before_buys(k, False)
    credited = late
    for month, event in sequence:
        if month == 2 and event["kind"] == "pay" and event["id"].startswith("sale_"):
            credited = post(credited, event)
    feed.require(credited == feed.before_buys(k, True), "STUDY_SALES")

    a_key, i_key = div_a["id"], div_i["id"]
    right_a = post(feed.initial(), div_a)["due"][a_key]
    feed.require(before["qty"]["A"] == 0 and before["due"][a_key] == right_a, "STUDY_A_RIGHT")
    # Покупки J-M не меняют количество I к его отсечке
    right_i = post(before, div_i)["due"][i_key]

    cash = before["cash"]
    phantom = _m_capacity(cash + right_a, second) - _m_capacity(cash, second)
    return dict(
        free_before=cash, outstanding_before=sum(before["due"].values()),
        div_a=right_a, div_i=right_i, phantom_m=phantom,
    )


def study():
    """Четыре изолированные сверки в порядке общей фикстуры"""
    cases = [_case(*args) for args in feed.PRIMARY]
    return {key: [case[key] for case in cases] for key in cases[0]}
