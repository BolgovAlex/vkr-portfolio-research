"""Заданные вручную вымышленные строки журнала и отдельные эффекты"""

from copy import deepcopy
from fractions import Fraction

import adapter


MODEL, REGIME = "B", "1"
A, B = "SYNTHETIC_01", "SYNTHETIC_02"
START, SECOND, END = adapter.FIRST_SIGNAL, adapter.SECOND_SIGNAL, adapter.CLOSE_DATES[-1]
FIRST = adapter.CLOSE_DATES[0]
FEE_BP = 3
CENT_MICRO = 10_000
INITIAL_MICRO = 100_000 * 1_000_000
EARNED = "2020-01-14"
NEW_MARK = "2020-01-10"
PAYMENT = "2020-02-05"
RELEASE = "2020-02-06"


def fee(qty, cents):
    return abs(qty) * cents * FEE_BP


def open_right():
    return {"security_id": A, "origin": EARNED, "planned": PAYMENT, "amount_micro": 180_000_000}


def sale_pending():
    return {"security_id": A, "origin": END, "release": RELEASE,
            "amount_micro": 100 * 10_100 * CENT_MICRO - fee(100, 10_100)}


def balance(state):
    stock = sum(qty * state["marks_cents"][sid] * CENT_MICRO for sid, qty in state["stock"].items())
    return state["cash_micro"] + sum(row["amount_micro"] for row in state["rights"] + state["unsettled"]) + stock


def snapshot(day):
    """Заполнить заданные остатки в искусственном примере"""
    bought = day >= FIRST
    sold = day == END
    cash = INITIAL_MICRO - (900 * 10_000 * CENT_MICRO + fee(900, 10_000) if bought else 0)
    if not bought:
        stock, marks = {}, {}
    else:
        mark = 10_100 if sold else 10_200 if day >= NEW_MARK else 10_000
        stock, marks = {A: 800 if sold else 900}, {A: mark}
    account = {
        "model": MODEL, "date": day, "stock": stock, "marks_cents": marks, "cash_micro": cash,
        "rights": [open_right()] if day >= EARNED else [], "unsettled": [sale_pending()] if sold else [],
    }
    return {**account, "nav_micro": balance(account)}


def order(sid, held, change, limit):
    return {"security_id": sid, "held": held, "change": change, "limit_cents": limit, "required_exit": False}


def prescribed_orders(signal):
    if signal == START:
        return [order(A, 0, 900, 10_500), order(B, 0, 1, 10_500)]
    return [order(A, 900, -100, 9_690)]


def decision(signal):
    orders = prescribed_orders(signal)
    reserve = sum(max(0, row["change"]) * row["limit_cents"] * (CENT_MICRO + FEE_BP) for row in orders)
    targets = {row["security_id"]: row["held"] + row["change"] for row in orders}
    return {"kind": "decision", "signal": signal, "date": signal, "payload": {
        "account": snapshot(signal),
        "stage": {"status": "OK", "source": "FIXED_SYNTHETIC_INPUT"},
        "verification": {"status": "OK", "checked": ["marks", "limits"]},
        "packet": {"status": "OK", "targets": targets, "orders": orders, "reserve_micro": reserve},
    }}


def recorded_fill(row, price, filled, release=None):
    return {"security_id": row["security_id"], "change": row["change"], "filled": filled, "price_cents": price,
            "fee_micro": fee(filled, price), "required_exit": row["required_exit"], "release": release}


def session(signal, day, previous):
    account = snapshot(day)
    prices = dict(account["marks_cents"])
    orders, fills = [], []
    if day == FIRST:
        orders = prescribed_orders(signal)
        prices[B] = 10_600
        fills = [recorded_fill(orders[0], prices[A], 900), recorded_fill(orders[1], prices[B], 0)]
    elif day == END:
        orders = prescribed_orders(signal)
        fills = [recorded_fill(orders[0], prices[A], -100, RELEASE)]
    earned = [open_right()] if day == EARNED else []
    earned_micro = sum(row["amount_micro"] for row in earned)
    cost = sum(row["fee_micro"] for row in fills)
    movement = sum(qty * (prices[sid] - previous["marks_cents"][sid]) * CENT_MICRO for sid, qty in previous["stock"].items())
    if account["nav_micro"] != previous["nav_micro"] + movement + earned_micro - cost:
        raise ValueError("Разрыв условной записи счета")
    return {"kind": "session", "signal": signal, "date": day, "payload": {
        "orders": orders, "market": {"status": "OK", "prices_cents": prices, "fills": fills},
        "income": {"status": "OK", "earned": earned, "paid": [], "rights": account["rights"], "earned_micro": earned_micro},
        "advance": {"status": "OK", "account": account, "price_micro": movement, "cost_micro": cost},
    }}


def make_log(stage):
    """Создать новые строки из одной спецификации вымышленного контроля"""
    rows = []
    previous = snapshot(START)
    for kind, signal, day in adapter.IDENTITIES:
        if kind == "decision":
            rows.append(decision(signal))
        else:
            row = session(signal, day, previous)
            rows.append(row)
            previous = row["payload"]["advance"]["account"]
    return {"model": MODEL, "regime": REGIME, "stage": stage, "rows": rows}


def request_for(prefix=None, year_start=None):
    return {"op": "compare_prefix", "model": MODEL, "regime": REGIME, "dates": list(adapter.CLOSE_DATES),
            "prefix": make_log("prefix") if prefix is None else prefix,
            "year_start": make_log("year") if year_start is None else year_start}


def account_from(row):
    payload = row["payload"]
    return payload["account"] if row["kind"] == "decision" else payload["advance"]["account"]


def compare_amounts(left, right):
    a = [account_from(row)["nav_micro"] for row in left]
    b = [account_from(row)["nav_micro"] for row in right]
    return a[-1] == b[-1], a == b


def rate_fraction(amount):
    return str(Fraction(amount, INITIAL_MICRO))


def one_buy(before, qty, cents):
    paid = qty * cents * CENT_MICRO + fee(qty, cents)
    return {"filled": qty, "nav_micro": before["nav_micro"] - fee(qty, cents), "cash_micro": before["cash_micro"] - paid,
            "cash_flow_micro": -paid}


def revalue(before, prices):
    affected = {**before, "marks_cents": prices}
    return {"filled": 0, "nav_micro": balance(affected), "cash_micro": before["cash_micro"], "cash_flow_micro": 0}


def same_nav_examples(before):
    evidence = []

    def save(case, alternative, normal_result, altered_result, **terms):
        if balance(before) != balance(alternative) or before["nav_micro"] != alternative["nav_micro"]:
            raise ValueError("Входящие NAV искусственных вариантов различаются")
        gap = altered_result["nav_micro"] - normal_result["nav_micro"]
        cash_gap = altered_result["cash_micro"] - normal_result["cash_micro"]
        flow_gap = altered_result["cash_flow_micro"] - normal_result["cash_flow_micro"]
        evidence.append({
            "case": case, "starting_scale_micro": INITIAL_MICRO, "common_nav_03_02_micro": before["nav_micro"],
            "cash_at_03_02_reference_micro": before["cash_micro"], "cash_at_03_02_alternative_micro": alternative["cash_micro"],
            "filled_reference": normal_result["filled"], "filled_alternative": altered_result["filled"],
            "next_nav_reference_micro": normal_result["nav_micro"], "next_nav_alternative_micro": altered_result["nav_micro"],
            "nav_delta_micro": gap, "nav_delta_fraction_of_initial": rate_fraction(gap),
            "cash_delta_micro": cash_gap, "cash_delta_fraction_of_initial": rate_fraction(cash_gap),
            "payment_flow_delta_micro": flow_gap, "payment_flow_delta_fraction_of_initial": rate_fraction(flow_gap),
            **terms,
        })

    # Условная доступность на входе меняется, стоимость требования сохраняется в NAV
    early = deepcopy(before)
    reclassified = 10 * 1_000_000
    early["cash_micro"] += reclassified
    early["unsettled"][0]["amount_micro"] -= reclassified
    cap, chosen, price = 10_500, 95, 10_000
    reserve_per_share = cap * (CENT_MICRO + FEE_BP)
    base_qty, alt_qty = (min(chosen, state["cash_micro"] // reserve_per_share) for state in (before, early))
    save("CASH", early, one_buy(before, base_qty, price), one_buy(early, alt_qty, price),
         amount_reclassified_micro=reclassified, desired=chosen, limit_reference_cents=cap, limit_alternative_cents=cap,
         execution_price_cents=price, reserve_requested_micro=chosen * reserve_per_share)

    # Одинаковая текущая отметка допускает разные количества по выпускам
    transfer = deepcopy(before)
    amount = 10
    transfer["stock"][A] -= amount
    transfer["stock"][B] = amount
    transfer["marks_cents"][B] = transfer["marks_cents"][A]
    price_a, price_b = 10_300, 10_000
    save("POSITION", transfer, revalue(before, {A: price_a}), revalue(transfer, {A: price_a, B: price_b}),
         quantity_moved=amount, common_current_mark_cents=before["marks_cents"][A],
         next_synthetic_a_cents=price_a, next_synthetic_b_cents=price_b)

    # Две новые условные инструкции при неизменном счете и общей цене
    qty, price, good, wrong = 10, 10_500, 10_500, 10_499
    if qty * good * (CENT_MICRO + FEE_BP) > before["cash_micro"]:
        raise ValueError("Недостаточная касса для условного сравнения лимитов")
    save("DECISION", before, one_buy(before, qty if price <= good else 0, price),
         one_buy(before, qty if price <= wrong else 0, price),
         desired=qty, limit_reference_cents=good, limit_alternative_cents=wrong, execution_price_cents=price)
    return evidence


def detection_checks(saved):
    results = []

    def record(case, mutation, edited, *, end_equal, series_equal, full_status, index=None, changed=()):
        left, right = (edited[key]["rows"] for key in ("prefix", "year_start"))
        final, series = compare_amounts(left, right)
        response = adapter.process(edited)
        if (final, series, response["status"], response.get("row_index")) != (end_equal, series_equal, full_status, index):
            raise ValueError(f"Контроль подмены расходится с постановкой: {case}, строка {index}")
        source = right[index] if index is not None else right[0]
        results.append({
            "case": case, "mutation": mutation, "changed_rows": "|".join(str(i + 1) for i in changed),
            "first_different_row": index + 1 if index is not None else "",
            "first_different_date": source["date"] if index is not None else "",
            "first_different_kind": source["kind"] if index is not None else "",
            "terminal_nav_detected": int(not final), "nav_series_detected": int(not series),
            "full_prefix_detected": int(response["status"] == "STOP"),
            "full_status": response["status"], "reason": response.get("reason", ""),
        })

    for i, original in enumerate(saved["year_start"]["rows"]):
        edited = deepcopy(saved)
        candidate = edited["year_start"]["rows"][i]
        account_from(candidate)["nav_micro"] += 1_000_000
        record("SINGLE_NAV", "Прибавлен 1 USD к записанному NAV", edited, end_equal=i < 23, series_equal=False,
               full_status="STOP", index=i, changed=(i,))

        edited = deepcopy(saved)
        payload = edited["year_start"]["rows"][i]["payload"]
        if original["kind"] == "decision":
            payload["packet"]["orders"][0]["limit_cents"] += 1
            mutation = "Лимит в решении изменен на один цент"
        else:
            payload["market"]["prices_cents"][A] += 1
            mutation = "Отметка в рыночной части изменена на один цент"
        record("SINGLE_NON_NAV", mutation, edited, end_equal=True, series_equal=True, full_status="STOP", index=i, changed=(i,))

    edited = deepcopy(saved)
    rows = edited["year_start"]["rows"]
    account_from(rows[1])["nav_micro"] += 1_000_000
    account_from(rows[9])["nav_micro"] -= 1_000_000
    record("OFFSET_NAV_SERIES", "Две промежуточные записи NAV изменены на +1 и -1 USD", edited, end_equal=True,
           series_equal=False, full_status="STOP", index=1, changed=(1, 9))

    edited = deepcopy(saved)
    terminal = account_from(edited["year_start"]["rows"][-1])
    terminal["cash_micro"] += 10_000_000
    terminal["unsettled"][0]["amount_micro"] -= 10_000_000
    record("OFFSET_COMPONENTS", "10 USD перенесены из выручки к расчету в кассу", edited, end_equal=True,
           series_equal=True, full_status="STOP", index=23, changed=(23,))

    edited = deepcopy(saved)
    terminal = account_from(edited["year_start"]["rows"][-1])
    terminal["stock"][A] -= 10
    terminal["stock"][B] = 10
    terminal["marks_cents"][B] = terminal["marks_cents"][A]
    record("OFFSET_POSITIONS", "10 акций заменены другим выпуском с той же отметкой", edited, end_equal=True,
           series_equal=True, full_status="STOP", index=23, changed=(23,))

    edited = deepcopy(saved)
    orders = edited["year_start"]["rows"]
    orders[0]["payload"]["packet"]["orders"][0]["limit_cents"] += 1
    orders[22]["payload"]["packet"]["orders"][0]["limit_cents"] -= 1
    record("OFFSET_DECISIONS", "Два записанных лимита изменены на +1 и -1 цент", edited, end_equal=True,
           series_equal=True, full_status="STOP", index=0, changed=(0, 22))

    edited = deepcopy(saved)
    for field in ("prefix", "year_start"):
        edited[field]["rows"][0]["payload"]["verification"]["synthetic_future_cents"] = 12_345
    record("SHARED_FUTURE_INPUT", "Одинаковое искусственное будущее поле в обеих ветках", edited,
           end_equal=True, series_equal=True, full_status="OK", changed=(0,))
    return results
