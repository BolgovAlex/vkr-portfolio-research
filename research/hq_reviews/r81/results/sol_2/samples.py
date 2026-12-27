"""Вымышленные пакеты соседних ролей и проверочные состояния счета."""

from copy import deepcopy
from fractions import Fraction

from adapter import CENT, FEE_BP, MODELS, OUTSIDE, Blocked, need, process


def order(security, held, change, limit, required=False):
    return {"security_id": security, "held": held, "change": change, "limit_cents": limit, "required_exit": required}


def fill(submission, price, filled, release=None):
    return {
        "security_id": submission["security_id"],
        "change": submission["change"], "filled": filled, "price_cents": price,
        "fee_micro": FEE_BP * abs(filled) * price, "required_exit": submission["required_exit"],
        "release": release,
    }


def actions(earned=(), paid=(), rights=()):
    return {
        "status": "OK", "rights": [dict(row) for row in rights],
        "earned": [dict(row) for row in earned], "paid": [dict(row) for row in paid],
        "earned_micro": sum(row["amount_micro"] for row in earned),
        "paid_micro": sum(row["amount_micro"] for row in paid),
    }


def official_request(case, fixture, model, calendar):
    need(fixture["label"] == "SYNTHETIC", f"artificial/{case}", "Ожидается вымышленный пример")
    account = deepcopy(fixture["account"]) | {"model": model}
    first = fixture["document"]["ids"][0]
    prices = fixture["prices_cents"]
    if case == 1:
        purchases = 30
        orders = [order(first, 0, purchases, 1050)]
        fills = [fill(orders[0], prices[first], purchases)]
        rights = actions()
    else:
        departing = next(security for security in account["stock"] if security not in fixture["document"]["ids"])
        # Ручной пакет для supplied targets: 10 покупок на лимите за 105,0315 USD
        # сокращаются до 9 при свободных 100 USD. Полная продажа сохраняется.
        purchases = 9
        orders = [order(first, 2, purchases, 1050), order(departing, 10, -10, 950, required=True)]
        fills = [fill(orders[0], prices[first], purchases), fill(orders[1], prices[departing], -10, "2019-02-06")]
        earned = []
        for event in fixture["events"]:
            security = event["security_id"]
            amount = Fraction(event["cash_usd"]) * account["stock"][security] * 1_000_000
            need(amount.denominator == 1, security, "Вымышленное право не в целых micro")
            earned.append({
                "security_id": security, "origin": fixture["date"], "planned": event["scheduled"],
                "amount_micro": int(amount),
            })
        rights = actions(earned, [*account["rights"], *earned])
    required = account["stock"].keys() | {item["security_id"] for item in orders}
    reserve = purchases * orders[0]["limit_cents"] * (CENT + FEE_BP)
    return {
        "op": "day", "model": model, "year": fixture["year"], "signal": fixture["signal"],
        "date": fixture["date"], "synthetic": True,
        "account": account, "calendar": calendar, "orders": orders, "reserve_micro": reserve,
        "actions": rights, "close": {
            "status": "OK", "prices_cents": {security: prices[security] for security in sorted(required)},
            "fills": fills,
        },
    }


def without_trade(account, calendar, year, signal, when, rights=()):
    return {
        "op": "day", "synthetic": True, "model": account["model"], "year": year,
        "signal": signal, "date": when, "account": account, "calendar": calendar,
        "orders": [], "reserve_micro": 0, "actions": actions(rights=rights),
        "close": {"status": "OK", "prices_cents": dict(account["marks_cents"]), "fills": []},
    }


def confirmed(request, key):
    answer = process(request)
    if answer["status"] != "OK":
        raise Blocked("STOP", key, f"Искусственный контроль не сошелся: {answer}")
    return answer


def examples(calendars, artificial):
    result = []
    for case, fixture in enumerate(artificial, start=1):
        for model in MODELS:
            request = official_request(case, fixture, model, calendars[fixture["year"]])
            answer = confirmed(request, f"case/{case}/{model}")
            result.append({"case": case, "model": model, "op": "day", "request": request, "response": answer})
    return result


def demonstrate(examples_, calendars):
    first, second = examples_[0], examples_[3]
    req, resp = second["request"], second["response"]
    trace = []
    account = resp["account"]
    for when in ("2019-02-04", "2019-02-05", "2019-02-06"):
        day = without_trade(account, calendars["2019"], "2019", req["signal"], when)
        answer = confirmed(day, f"release/{when}")
        trace.append({
            "date": when, "previous_cash_micro": account["cash_micro"], "released_micro": answer["released_micro"],
            "close_cash_micro": answer["account"]["cash_micro"],
            "pending_micro": sum(row["amount_micro"] for row in answer["account"]["unsettled"]),
            "nav_micro": answer["account"]["nav_micro"],
        })
        account = answer["account"]

    refused = deepcopy(req)
    sale = refused["orders"][1]
    code = sale["security_id"]
    refused["close"]["prices_cents"][code] = sale["limit_cents"] - 1
    refused["close"]["fills"][1] = fill(sale, sale["limit_cents"] - 1, 0)
    rejected = confirmed(refused, "rejected_required_sale")

    beyond = {"security_id": "SYNTHETIC_99", "origin": "2021-12-29", "release": OUTSIDE, "amount_micro": 123_400}
    open_right = {"security_id": "SYNTHETIC_99", "origin": "2021-12-29", "planned": OUTSIDE, "amount_micro": 10_000}
    ending_account = {
        "model": "H", "date": "2021-12-30", "cash_micro": 1_000_000, "unsettled": [beyond],
        "rights": [open_right], "stock": {}, "marks_cents": {}, "nav_micro": 1_133_400,
    }
    end = without_trade(ending_account, calendars["2021"], "2021", "2021-11-30", "2021-12-31", [open_right])
    end_answer = confirmed(end, "right_censored_sale_and_right")

    def compact(record):
        request, response = record["request"], record["response"]
        return {
            "case": record["case"], "date": request["date"],
            "incoming_cash_micro": request["account"]["cash_micro"],
            "reserve_micro": request["reserve_micro"], "close_cash_micro": response["account"]["cash_micro"],
            "fees_micro": response["fees_micro"], "nav_micro": response["account"]["nav_micro"],
            "earned_micro": request["actions"]["earned_micro"], "paid_micro": request["actions"]["paid_micro"],
            "unsettled": response["account"]["unsettled"],
        }

    return {
        "official_cases": [compact(first), compact(second)],
        "release_trace": trace,
        "rejected_required_sale": {
            "request": refused, "response": rejected, "failed_exits": rejected["failed_exits"],
        },
        "year_end_pending": {"request": end, "response": end_answer},
    }


def negative_probes(request):
    probes = []
    code = request["orders"][0]["security_id"]

    def add(name, altered, expected):
        answer = process(altered)
        need(answer["status"] == expected and set(answer) == {"status", "issues"}, name,
             "Отказ не остановил выдачу счета")
        probes.append({
            "case": name, "status": answer["status"], "key": answer["issues"][0]["key"],
            "reason": answer["issues"][0]["reason"],
        })

    altered = deepcopy(request)
    altered["close"]["fills"][0].update(filled=0, fee_micro=0)
    add("omitted_executable_fill_and_fee", altered, "STOP")
    altered = deepcopy(request)
    altered["close"]["fills"].pop(0)
    add("submission_missing_in_fill_list", altered, "STOP")
    altered = deepcopy(request)
    altered["close"]["fills"][0]["fee_micro"] = 0
    add("wrong_fee", altered, "STOP")
    altered = deepcopy(request)
    del altered["close"]["prices_cents"][code]
    add("unknown_required_close", altered, "UNKNOWN")
    altered = deepcopy(request)
    altered["close"]["prices_cents"]["SYNTHETIC_FUTURE"] = 1
    add("price_outside_current_keys", altered, "STOP")
    altered = deepcopy(request)
    altered["account"]["nav_micro"] += 1
    add("wrong_incoming_nav", altered, "STOP")
    altered = deepcopy(request)
    altered["actions"]["earned"].append(deepcopy(altered["actions"]["earned"][0]))
    add("duplicate_grant", altered, "STOP")
    altered = deepcopy(request)
    altered["actions"]["paid"].pop()
    add("missing_zero_payment", altered, "STOP")
    altered = deepcopy(request)
    altered["close"]["fills"][1]["release"] = "2019-02-05"
    add("release_on_settlement_close", altered, "STOP")
    altered = deepcopy(request)
    altered["account"]["cash_micro"] -= 10_000_000
    altered["account"]["nav_micro"] -= 10_000_000
    add("current_sale_and_payment_cannot_fund_buy_reserve", altered, "STOP")
    altered = deepcopy(request)
    altered["signal"] = "2018-12-31"
    add("stale_signal", altered, "STOP")
    altered = deepcopy(request)
    altered["synthetic"] = False
    add("nonsynthetic_account", altered, "STOP")
    altered = deepcopy(request)
    altered["op"] = "verify"
    add("solver_verification_outside_day", altered, "STOP")
    return probes
