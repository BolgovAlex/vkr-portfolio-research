"""Локальная остановка вымышленной книги и общая граница сравнения."""

from copy import deepcopy
from decimal import Decimal, ROUND_HALF_EVEN, localcontext

from adapter import process
from prefix import CALENDARS, MODELS, PAIR_KEYS, common_prefix
from static import YEARS, check


SEC = {model: f"CUSIP.ZZ{i:07d}" for i, model in enumerate(MODELS, start=1)}
CENT = 10_000
START_NAV = 100_000_000_000
QUANTITY = 100


def empty_account(year, model):
    return {"model": model, "date": CALENDARS[year][0], "cash_micro": START_NAV, "nav_micro": START_NAV,
            "stock": {}, "marks_cents": {}, "rights": [], "unsettled": []}


def order(code, held, change, limit, required=False):
    return {"security_id": code, "held": held, "change": change, "limit_cents": limit, "required_exit": required}


def fill(submission, price, quantity, release=None):
    return {key: submission[key] for key in ("security_id", "change", "required_exit")} | {
        "price_cents": price, "filled": quantity, "fee_micro": abs(quantity) * price * 3, "release": release,
    }


def actions(paid=(), earned=(), remaining=()):
    return {
        "status": "OK", "rights": [dict(row) for row in remaining],
        "earned": [dict(row) for row in earned], "paid": [dict(row) for row in paid],
        "earned_micro": sum(row["amount_micro"] for row in earned),
        "paid_micro": sum(row["amount_micro"] for row in paid),
    }


def request(year, calendar, account, signal, when, quote_sheet, orders=(), fills=(), income=None):
    orders = list(orders)
    needed = account["stock"].keys() | {item["security_id"] for item in orders}
    prices = {code: quote_sheet[code] for code in sorted(needed) if quote_sheet.get(code) is not None}
    reserve = sum(max(item["change"], 0) * item["limit_cents"] * (CENT + 3) for item in orders)
    return {
        "op": "day", "synthetic": True, "year": year, "model": account["model"], "signal": signal, "date": when,
        "account": account, "calendar": calendar, "orders": orders, "reserve_micro": reserve,
        "close": {"status": "OK", "prices_cents": prices, "fills": list(fills)},
        "actions": actions() if income is None else income,
    }


def boundary(case, condition, req, answer, key=None, reason=None):
    if answer["status"] == "OK":
        issue = {"key": key, "reason": reason}
        confirmed = answer["account"]["date"]
    else:
        issue = answer["issues"][0]
        confirmed = req["account"]["date"]
        check(set(answer) == {"status", "issues"}, (case, req["date"]), "Отказ вернул частичный счет", "synthetic")
    return {
        "case": case, "year": req["year"], "model": req["model"], "signal": req["signal"], "date": req["date"],
        "op": req["op"], "key": issue["key"], "condition": condition, "status": answer["status"],
        "reason": issue["reason"], "last_confirmed": confirmed,
    }


def step(case, condition, req, expected, key=None, reason=None):
    answer = process(req)
    check(answer["status"] == expected, (case, req["year"], req["date"]),
          f"Не совпал ожидаемый статус {expected}: {answer}", "synthetic")
    return answer, boundary(case, condition, req, answer, key=key, reason=reason)


def toy_paths(year, calendar):
    signal, *dates = CALENDARS[year][:6]
    if year == "2019":
        blocked, day_prices = "H", ((1120, 1050, 1030), (None, 1190, 1080), (None, 1230, 1110), (None, 1290, 1160))
    else:
        blocked, day_prices = "B", ((1040, 1110, 1010), (1160, None, 1070), (1210, None, 1110), (1280, None, 1140))
    missing_code = SEC[blocked]
    accounts = {model: empty_account(year, model) for model in MODELS}
    paths = {model: [{"date": signal, "nav_micro": START_NAV, "status": "OK"}] for model in MODELS}
    faults, proofs, calls = {}, [], []
    for position, when in enumerate(dates):
        source = (1000, 1000, 1000) if position == 0 else day_prices[position - 1]
        quotes = {SEC[model]: price for model, price in zip(MODELS, source, strict=True)}
        for model in MODELS:
            if model in faults:
                continue
            code = SEC[model]
            orders = [order(code, 0, QUANTITY, 1050)] if position == 0 else []
            fills = [fill(orders[0], 1000, QUANTITY)] if orders else []
            req = request(year, calendar, accounts[model], signal, when, quotes, orders, fills)
            expected = "UNKNOWN" if position == 2 and model == blocked else "OK"
            answer = process(req)
            check(answer["status"] == expected, (year, when, model),
                  f"Не совпал ожидаемый статус {expected}", "synthetic")
            calls.append({"year": year, "model": model, "date": when, "status": answer["status"]})
            if position == 2:
                proof = boundary(
                    "missing_close", "required_for_held_issue" if model == blocked else "outside_positions_and_orders",
                    req, answer, key=missing_code, reason="Ключ отсутствует в позициях и подачах",
                )
                proofs.append(proof)
            if answer["status"] == "OK":
                accounts[model] = answer["account"]
                paths[model].append({"date": when, "nav_micro": accounts[model]["nav_micro"], "status": "OK"})
            else:
                faults[model] = (when, answer["status"], answer["issues"][0]["key"])
                paths[model].append({"date": when, "nav_micro": None, "status": answer["status"]})
    return paths, faults, proofs, calls, accounts


def log_bp(second, first, other_second, other_first):
    with localcontext() as ctx:
        ctx.prec = 84
        ratio = Decimal(second * other_first) / Decimal(other_second * first)
        basis = (10_000 * ratio.ln()).quantize(Decimal("0.000000000001"), rounding=ROUND_HALF_EVEN)
    return format(basis, "f")


def compare(year, paths, faults):
    boundaries = common_prefix(paths)
    horizon = boundaries["H-B-M"]
    first_break = min(((when, model, status, key) for model, (when, status, key) in faults.items()), default=None)
    if first_break:
        when, model, status, key = first_break
        break_text = f"{when} {model} {status} {key}"
    else:
        break_text = ""
    main, pairs = [], []
    for pair in PAIR_KEYS:
        left, right = pair.split("-")
        n = horizon["transitions"]
        difference = log_bp(paths[left][n]["nav_micro"], paths[left][0]["nav_micro"],
                            paths[right][n]["nav_micro"], paths[right][0]["nav_micro"]) if n else None
        main.append({
            "year": year, "pair": pair, **horizon, "log_diff_bp": difference,
            "status": "OK" if n else "UNKNOWN", "first_break": break_text,
        })
        longer = boundaries[pair]
        pairs.append({"year": year, "pair": pair, **longer,
                      "longer_than_common": longer["transitions"] > n, "scope": "DIAGNOSTIC_ONLY"})
    own_last = {}
    for model, rows in paths.items():
        own_last[model] = next(row for row in reversed(rows) if row["status"] == "OK")
    common = {model: paths[model][horizon["transitions"]]["nav_micro"] for model in MODELS}
    order = {
        "common_nav_micro": common,
        "last_own": own_last,
        "common_order": sorted(MODELS, key=lambda model: -common[model]),
        "naive_incomparable_order": sorted(MODELS, key=lambda model: -own_last[model]["nav_micro"]),
        "naive_mismatched_H_B_bp": log_bp(own_last["H"]["nav_micro"], paths["H"][0]["nav_micro"],
                                         own_last["B"]["nav_micro"], paths["B"][0]["nav_micro"]),
        "first_break": break_text,
        **horizon,
    }
    return main, pairs, order


def seeded(model, when, code, cash=100_000_000, rights=()):
    return {
        "model": model, "date": when, "stock": {code: QUANTITY}, "marks_cents": {code: 1000},
        "cash_micro": cash, "rights": [dict(row) for row in rights], "unsettled": [],
        "nav_micro": cash + QUANTITY * 1000 * CENT + sum(row["amount_micro"] for row in rights),
    }


def dependency_examples(calendar):
    result = []
    code = SEC["H"]
    year, signal, when = "2019", "2019-01-31", "2019-02-01"
    account = seeded("H", signal, code)
    sale = order(code, QUANTITY, -QUANTITY, 950, required=True)
    refused = request(year, calendar, account, signal, when, {code: 949}, [sale], [fill(sale, 949, 0)])
    answer, row = step("mandatory_exit", "known_close_below_limit", refused, "OK", key=code,
                       reason="Позиция сохранена, следующий сигнал блокируется")
    check(answer["failed_exits"] == [code], code, "Нет признака отказа обязательного выхода", "synthetic")
    result.append(row)
    partial = deepcopy(refused)
    del partial["close"]["prices_cents"][code]
    _, row = step("mandatory_exit", "required_close_missing", partial, "UNKNOWN")
    result.append(row)
    unresolved = set(answer["failed_exits"])
    old_account = answer["account"]
    next_signal = next(row["date"] for row in calendar if row["signal"] == "1" and row["date"] > when)
    continuation = [d for d in CALENDARS[year] if when < d <= next_signal]
    for date in continuation:
        further = request(year, calendar, old_account, signal, date, {code: 948})
        subsequent = process(further)
        check(subsequent["status"] == "OK", date, "Не подтверждено продолжение прежнего окна", "synthetic")
        old_account = subsequent["account"]
        unresolved.update(subsequent["failed_exits"])
    check(old_account["date"] == next_signal and unresolved == {code} and code in old_account["stock"],
          next_signal, "Признак отказа исчез до следующего сигнала", "synthetic")
    result.append(boundary(
        "mandatory_exit", "valued_until_next_signal_without_new_order", further, subsequent, key=code,
        reason="Закрытие подтверждено, подача на новом сигнале блокируется сохраненным отказом",
    ))
    refusal_gate = {
        "failed_exit_date": when, "next_signal": next_signal, "confirmed_close": old_account["date"],
        "additional_confirmed_sessions": len(continuation), "unresolved": sorted(unresolved),
        "next_decision": "STOP",
    }

    code2 = SEC["B"]
    for with_position in (False, True):
        held = code if with_position else code2
        account = seeded("H", signal, held)
        income = {"status": "STOP", "issues": [{"key": f"events/{code}", "reason": "Неподдержанное событие"}]} \
            if with_position else actions()
        req = request(year, calendar, account, signal, when, {code: 1000, code2: 1000}, income=income)
        _, row = step("unsupported_event", "positive_opening_position" if with_position else "zero_opening_position",
                      req, "STOP" if with_position else "OK", key=code,
                      reason="По нулевой позиции право не возникает")
        result.append(row)

    friday, monday, open_day = "2019-09-27", "2019-09-30", "2019-10-01"
    upcoming = {"security_id": code, "origin": friday, "planned": "2019-09-29", "amount_micro": 20_000_000}
    account = seeded("H", friday, code, rights=[upcoming])
    previous_signal = "2019-08-30"
    req = request(year, calendar, account, previous_signal, monday, {code: 1000}, income=actions(paid=[upcoming]))
    monday_result, row = step("dividend_access", "signal_close_payment", req, "OK", key=code,
                              reason="Сумма остается требованием для сигнала")
    result.append(row)
    check(monday_result["decision_account"]["cash_micro"] == 100_000_000
          and monday_result["account"]["cash_micro"] == 120_000_000, monday, "Платеж попал в кассу сигнала", "synthetic")
    bought = order(code, QUANTITY, 10, 1050)
    req = request(year, calendar, monday_result["account"], monday, open_day, {code: 1000},
                  [bought], [fill(bought, 1000, 10)])
    _, row = step("dividend_access", "reserve_exceeds_signal_cash_despite_payment", req, "STOP")
    result.append(row)
    req = request(year, calendar, monday_result["account"], monday, open_day, {code: 1000})
    following, row = step("dividend_access", "available_on_next_open", req, "OK", key=code,
                          reason="Выплата доступна на открытии без повторного начисления")
    result.append(row)
    check(following["decomposition"]["dividends_available_at_open_micro"] == upcoming["amount_micro"],
          open_day, "Выплата не стала доступной на открытии", "synthetic")
    return result, {
        "payment_date": monday, "available_open": open_day, "cash_for_decision_micro": 100_000_000,
        "cash_at_close_micro": 120_000_000, "paid_micro": upcoming["amount_micro"],
    }, refusal_gate


def analyze(calendars):
    comparison, pairs, proofs, calls = [], [], [], []
    histories, ranks = {}, {}
    for year in YEARS:
        paths, faults, rows, calls_here, accounts = toy_paths(year, calendars[year])
        main, separate, rank = compare(year, paths, faults)
        comparison.extend(main)
        pairs.extend(separate)
        proofs.extend(rows)
        calls.extend(calls_here)
        histories[year] = {"paths": paths, "last_confirmed_accounts": accounts}
        ranks[year] = rank
    conditions, payment, refusal_gate = dependency_examples(calendars["2019"])
    proofs.extend(conditions)
    no_overlap = {model: [{"date": CALENDARS["2019"][0], "nav_micro": START_NAV, "status": "OK"}]
                  for model in MODELS}
    zero_comparison, _, _ = compare("2019", no_overlap, {})
    check(all(row["status"] == "UNKNOWN" and row["log_diff_bp"] is None for row in zero_comparison),
          "zero transitions", "Без переходов разность должна быть UNKNOWN", "synthetic")
    summary = {
        "years": ranks, "checked_dependency_variants": len(proofs), "dividend_access_example": payment,
        "mandatory_exit_gate_example": refusal_gate, "trajectory_operation_calls": len(calls),
        "zero_transition_comparison": zero_comparison,
    }
    return summary, {
        "boundaries.csv": proofs, "comparison.csv": comparison, "pair_diagnostics.csv": pairs,
        "synthetic_calls.csv": calls,
    }, histories
