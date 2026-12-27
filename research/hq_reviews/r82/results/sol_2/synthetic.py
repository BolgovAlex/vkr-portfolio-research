"""Полные вымышленные последовательности из заданных количеств."""

from copy import deepcopy
from fractions import Fraction

from adapter import CENT, FEE_BP, MODELS, OUTSIDE, START_NAV, YEARS, need, process


def initial(model, signal):
    return {
        "model": model, "date": signal, "cash_micro": START_NAV, "nav_micro": START_NAV,
        "stock": {}, "marks_cents": {}, "unsettled": [], "rights": [],
    }


def packet(snapshot, stock, marks):
    active = set(snapshot["active"])
    orders = []
    for security in sorted(active | stock.keys()):
        held = stock.get(security, 0)
        target = snapshot["targets"][security]["shares"] if security in active else 0
        change = target - held
        if not change:
            continue
        mark = marks[security]
        limit = (105 * mark) // 100 if change > 0 else (95 * mark + 99) // 100
        orders.append({"security_id": security, "held": held, "change": change, "limit_cents": limit,
                       "required_exit": security not in active})
    reserve = sum(max(order["change"], 0) * order["limit_cents"] * (CENT + FEE_BP) for order in orders)
    return orders, reserve


class Fixture:
    """Ручные поставщики действий и цен для одного вымышленного документа."""

    def __init__(self, source, calendar):
        need(source["label"] == "SYNTHETIC", source["year"], "Ожидается вымышленный календарь")
        self.year = source["year"]
        self.calendar = calendar
        self.signals = source["signals"]
        self.sessions = source["sessions"]
        self.trading = tuple(row["date"] for row in calendar if row["trading"] == "1")
        self.settling = tuple(row["date"] for row in calendar if row["settlement"] == "1")
        need(tuple(sorted(self.sessions)) == self.trading[1:], self.year, "Неполная вымышленная сетка")

    def release(self, when):
        after = [day for day in self.settling if day > when]
        return next((day for day in self.trading if day > after[1]), OUTSIDE) if len(after) >= 2 else OUTSIDE

    def close(self, account, orders, when, prices):
        required = account["stock"].keys() | {order["security_id"] for order in orders}
        known = {key: prices[key] for key in sorted(required) if key in prices}
        fills = []
        for order in orders:
            security, change, limit = (order[k] for k in ("security_id", "change", "limit_cents"))
            if security not in known:
                return {"status": "UNKNOWN", "issues": [{"key": f"prices/{security}", "reason": "Нет нужной цены"}]}
            price = known[security]
            executed = price <= limit if change > 0 else price >= limit
            filled = change if executed else 0
            fills.append({
                "security_id": security,
                "change": change, "filled": filled, "price_cents": price,
                "fee_micro": abs(filled) * FEE_BP * price,
                "required_exit": order["required_exit"], "release": self.release(when) if filled < 0 else None,
            })
        return {"status": "OK", "prices_cents": known, "fills": fills}

    def actions(self, account, when, events):
        earned, no_position = [], []
        for event in events:
            security = event["security_id"]
            qty = account["stock"].get(security, 0)
            if not qty:
                no_position.append(security)
                continue
            if (event["kind"], event["status"]) != ("dividends", "CONDITIONAL") or not event["scheduled"]:
                return {"status": "STOP", "issues": [
                    {"key": f"{when}/{security}", "reason": "Неподдержанное событие по входящей позиции"},
                ]}, no_position
            amt = Fraction(event["cash_usd"]) * qty * 1_000_000
            need(amt.denominator == 1, (when, security), "Сумма вымышленного права не в целых micro")
            earned.append({
                "security_id": security, "origin": when, "planned": event["scheduled"], "amount_micro": int(amt),
            })
        before = [*account["rights"], *earned]
        paid = [row for row in before if row["planned"] != OUTSIDE and row["planned"] <= when]
        return {
            "status": "OK", "rights": [dict(row) for row in before if row not in paid],
            "earned": [dict(row) for row in earned], "paid": [dict(row) for row in paid],
            "earned_micro": sum(row["amount_micro"] for row in earned),
            "paid_micro": sum(row["amount_micro"] for row in paid),
        }, no_position

    def request(self, account, when, *, day_data=None):
        day = self.sessions[when] if day_data is None else day_data
        signal = day["signal"]
        roster = self.signals[signal]
        if when == roster["next_session"]:
            orders, reserve = packet(roster, account["stock"], roster["marks_cents"])
        else:
            orders, reserve = [], 0
        actions, no_position = self.actions(account, when, day["events"])
        return {
            "op": "day", "synthetic": True, "model": account["model"], "year": self.year,
            "signal": signal, "date": when, "calendar": self.calendar, "account": account,
            "orders": orders, "reserve_micro": reserve, "actions": actions,
            "close": self.close(account, orders, when, day["prices_cents"]),
        }, no_position


def flatten(request, result, no_position):
    account, prior = result["account"], request["account"]
    detail = result["decomposition"]
    fills = request["close"]["fills"]
    return {
        "year": request["year"], "model": request["model"], "signal": request["signal"], "date": request["date"],
        "previous": prior["date"], "next_signal_here": result["decision_account"] is not None,
        "orders": len(request["orders"]), "bought": sum(max(f["filled"], 0) for f in fills),
        "sold": sum(max(-f["filled"], 0) for f in fills),
        "price_move_micro": detail["price_move_micro"], "earned_micro": detail["earned_micro"],
        "paid_micro": detail["paid_micro"], "fees_micro": result["fees_micro"],
        "released_sale_micro": result["released_micro"],
        "dividends_available_at_open_micro": detail["dividends_available_at_open_micro"],
        "open_cash_micro": detail["cash_open_micro"], "cash_micro": account["cash_micro"],
        "cash_at_new_signal_micro": None if result["decision_account"] is None else result["decision_account"]["cash_micro"],
        "buy_with_fee_micro": detail["buy_with_fee_micro"], "new_sales_pending_micro": detail["sale_to_settlement_micro"],
        "pending_micro": sum(row["amount_micro"] for row in account["unsettled"]),
        "outstanding_rights_micro": sum(row["amount_micro"] for row in account["rights"]),
        "zero_grants": sum(row["amount_micro"] == 0 for row in request["actions"]["earned"]),
        "ignored_without_position": "|".join(no_position),
        "stock_micro": sum(quantity * account["marks_cents"][key] * CENT for key, quantity in account["stock"].items()),
        "previous_nav_micro": prior["nav_micro"], "nav_micro": account["nav_micro"],
    }


def walk(fixture, model):
    account = initial(model, fixture.trading[0])
    rows, requests = [], {}
    for when in fixture.trading[1:]:
        req, ignored = fixture.request(account, when)
        answer = process(req)
        need(answer["status"] == "OK", f"{fixture.year}/{model}/{when}",
             f"Вымышленный переход не сошелся: {answer}", answer["status"])
        need(not answer["failed_exits"], f"{fixture.year}/{model}/{when}", "Отказ в базовой вымышленной цепочке")
        rows.append(flatten(req, answer, ignored))
        requests[when] = req, answer
        account = answer["account"]
    totals = {
        "year": fixture.year, "model": model, "sessions": len(rows),
        "start": fixture.trading[0], "end": account["date"], "nav_micro": account["nav_micro"],
        "cash_micro": account["cash_micro"], "rights_micro": rows[-1]["outstanding_rights_micro"],
        **{k: sum(row[k] for row in rows) for k in ("bought", "sold", "price_move_micro",
                                                  "earned_micro", "paid_micro", "fees_micro", "zero_grants")},
    }
    expected = (252, 100_047_911_000, 4_000_000, 312, 176, 0, 49_375_000, 45_375_000, 1_464_000)
    actual = tuple(totals[key] for key in ("sessions", "nav_micro", "rights_micro", "bought", "sold",
                                         "price_move_micro", "earned_micro", "paid_micro", "fees_micro"))
    need(actual == expected, f"{fixture.year}/{model}", "Итоги условной цепочки расходятся с контрактом")
    return totals, rows, requests


def adversarial(fixture, baseline):
    result, states = [], []

    def store(name, request, expected):
        answer = process(request)
        need(answer["status"] == expected, name, f"Неверный результат искусственной подмены: {answer}")
        key = answer["issues"][0]["key"] if "issues" in answer else ",".join(answer["failed_exits"])
        verified = request["account"]["date"] if "account" not in answer else answer["account"]["date"]
        if expected != "OK":
            need(set(answer) == {"status", "issues"}, name, "Отказ выдал частичный учет")
        states.append({
            "case": name, "year": fixture.year, "date": request["date"],
            "account_before": request["account"],
            "last_confirmed_account": answer.get("account", request["account"]),
            "outcome": answer,
        })
        return {
            "case": name, "year": fixture.year, "date": request["date"], "source_signal": request["signal"],
            "status": expected, "key": key, "last_verified": verified,
            "previous_nav_micro": request["account"]["nav_micro"],
            "failed_exits": "|".join(answer.get("failed_exits", ())),
            "reason": answer["issues"][0]["reason"] if "issues" in answer else None,
            "next_decision": None,
        }

    first, _ = baseline[fixture.trading[1]]
    altered = deepcopy(first)
    altered["close"]["fills"][0].update(filled=0, fee_micro=0)
    result.append(store("omit_executable_fill_and_commission", altered, "STOP"))

    accrual = next(req for req, _ in baseline.values() if req["actions"]["rights"])
    altered = deepcopy(accrual)
    booked = altered["actions"]["rights"].pop(0)
    altered["actions"]["paid"].append(booked)
    altered["actions"]["paid_micro"] += booked["amount_micro"]
    result.append(store("pay_open_right_early", altered, "STOP"))

    ordinary = next(req for req, _ in baseline.values() if req["account"]["stock"] and not req["orders"])
    altered = deepcopy(ordinary)
    del altered["close"]["prices_cents"][min(ordinary["account"]["stock"])]
    result.append(store("omit_held_mark_without_order", altered, "UNKNOWN"))

    exit_day = next(req for req, _ in baseline.values() if any(order["required_exit"] for order in req["orders"]))
    altered = deepcopy(exit_day)
    exit_order = next(order for order in exit_day["orders"] if order["required_exit"])
    code = exit_order["security_id"]
    prices = altered["close"]["prices_cents"] | {code: exit_order["limit_cents"] - 1}
    altered["close"] = fixture.close(altered["account"], altered["orders"], altered["date"], prices)
    row = store("mandatory_sale_below_limit", altered, "OK")
    need(row["failed_exits"] == code, code, "Не отмечен остаток после обязательного выхода")
    result.append(row | {"next_decision": "STOP"})

    changed_day = deepcopy(fixture.sessions[first["date"]])
    changed_day["events"][0].update(status="STOP", cash_usd="", scheduled="")
    indifferent, ignored = fixture.request(first["account"], first["date"], day_data=changed_day)
    need(bool(ignored) and process(indifferent) == baseline[first["date"]][1],
         fixture.year, "Событие по нулевому остатку изменило день")
    result.append(store("unknown_event_on_zero_opening_position", indifferent, "OK") |
                  {"key": f"actions/{first['date']}/{ignored[0]}", "reason": "Событие по нулевому остатку"})
    changed_day = deepcopy(fixture.sessions[exit_day["date"]])
    changed_day["events"][0].update(status="STOP", cash_usd="", scheduled="")
    stopped, _ = fixture.request(exit_day["account"], exit_day["date"], day_data=changed_day)
    result.append(store("unknown_event_on_positive_opening_position", stopped, "STOP"))
    return result, states


def signal_payment(fixture, baseline):
    """Добавить вымышленный платеж с воскресным сроком к понедельнику-сигналу."""
    signal, friday, sunday, following = "2019-09-30", "2019-09-27", "2019-09-29", "2019-10-01"
    friday_request, _ = baseline[friday]
    code = min(friday_request["account"]["stock"])
    changed = deepcopy(fixture.sessions[friday])
    changed["events"].append({
        "kind": "dividends", "status": "CONDITIONAL", "security_id": code,
        "cash_usd": "1", "scheduled": sunday,
    })
    request, _ = fixture.request(friday_request["account"], friday, day_data=changed)
    friday_close = process(request)
    need(friday_close["status"] == "OK", friday, "Отказ искусственного начисления перед выходными")
    request, _ = fixture.request(friday_close["account"], signal)
    monday = process(request)
    need(monday["status"] == "OK" and monday["decision_account"] is not None, signal, "Отказ в день сигнала")
    request, _ = fixture.request(monday["account"], following)
    tuesday = process(request)
    booked = monday["decomposition"]["paid_micro"]
    need(tuesday["status"] == "OK" and booked > 0
         and tuesday["decomposition"]["dividends_available_at_open_micro"] == booked,
         following, "Платеж не стал доступен на следующем открытии")
    constrained = deepcopy(request)
    test_cash = constrained["reserve_micro"] + booked - 1
    account = constrained["account"]
    account["nav_micro"] += test_cash - account["cash_micro"]
    account["cash_micro"] = test_cash
    gate = process(constrained)
    need(gate["status"] == "STOP" and gate["issues"][0]["key"] == "reserve_micro",
         signal, "Выплата после сигнала использована в резерве")
    return {
        "security_id": code, "planned": sunday, "payment_close": signal, "availability_open": following,
        "paid_micro": booked, "cash_at_decision_micro": monday["decision_account"]["cash_micro"],
        "cash_at_close_micro": monday["account"]["cash_micro"],
        "reserved_against": "decision_account.cash_micro",
        "released_dividends_at_open_micro": tuesday["decomposition"]["dividends_available_at_open_micro"],
        "reserved_with_same_day_payment_test": gate["status"],
    }


def analyze(fixtures, calendars):
    totals, tables, probes, states = [], {}, [], []
    payment = None
    for year in YEARS:
        fixture = Fixture(fixtures[year], calendars[year])
        all_rows = []
        for model in MODELS:
            total, rows, requests = walk(fixture, model)
            totals.append(total)
            all_rows.extend(rows)
            if model == "H":
                observations, snapshots = adversarial(fixture, requests)
                probes.extend(observations)
                states.extend(snapshots)
                if year == "2019":
                    payment = signal_payment(fixture, requests)
        tables[f"synthetic_days_{year}.csv"] = all_rows
    return (
        {"books": totals, "weekend_payment": payment, "probes": len(probes)},
        tables | {"synthetic_probes.csv": probes},
        states,
    )
