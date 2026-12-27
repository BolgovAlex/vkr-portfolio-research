"""Изолированные проверки закрытия на общем искусственном примере"""

from copy import deepcopy

from adapter import practice, process


CENT_MICRO = 10_000
CASH_MICRO = 100_000_000_000


def account_at(example, signal, model, stock):
    marks = {issue: example.price(issue, signal) for issue in stock}
    equity = sum(stock[issue] * marks[issue] * CENT_MICRO for issue in stock)
    return {"model": model, "date": signal, "cash_micro": CASH_MICRO, "unsettled": [],
            "rights": [], "stock": stock.copy(), "marks_cents": marks, "nav_micro": CASH_MICRO + equity}


def order(issue, held, change, limit, required=False):
    return {"security_id": issue, "held": held, "change": change, "limit_cents": limit, "required_exit": required}


def common_fields(example, signal, day, account):
    return {"model": account["model"], "signal": signal, "date": day, "days": example.days.copy(), "account": account}


def close_request(example, signal, day, account, orders, prices=None):
    if prices is None:
        _, prices = example.session(signal, day)
    required = account["stock"].keys() | {row["security_id"] for row in orders}
    quote_slice = {field: [row for row in prices[field] if row["security_id"] in required]
                   for field in ("closes", "execution")}
    return {"op": "close", **common_fields(example, signal, day, account), "orders": orders,
            **quote_slice, "settlement": prices["settlement"]}


def verified_call(function, request):
    prior = deepcopy(request)
    answer = function(request)
    if request != prior:
        raise ValueError("SYNTHETIC_REQUEST_MUTATED")
    return {"request": request, "response": answer}


def run_examples():
    example = practice.Example()
    rights = practice.kernel("sol_3")
    advance = practice.kernel("sol_2")

    first_signal = example.signals[0]
    entry = example.windows[0]["days"][0]
    asset = practice.IDS[0]
    buy_close = example.price(asset, entry)
    e_cash = account_at(example, first_signal, "E", {})
    c_cash = account_at(example, first_signal, "C", {})
    buy_ok = [order(asset, 0, 10, buy_close)]
    buy_outside = [order(asset, 0, 10, buy_close - 1)]
    buy_request = close_request(example, first_signal, entry, e_cash, buy_ok)
    cases = {
        "buy_at_limit": verified_call(process, buy_request),
        "buy_one_cent_outside": verified_call(process, close_request(example, first_signal, entry, e_cash, buy_outside)),
        "cash_control_empty": verified_call(process, close_request(example, first_signal, entry, c_cash, [])),
    }
    for source in ("closes", "execution"):
        limited = {**buy_request, source: [row for row in buy_request[source] if row["security_id"] != asset]}
        cases[f"missing_required_{source}"] = verified_call(process, limited)

    signal = example.signals[1]
    day, next_day, payout, release = example.windows[1]["days"][:4]
    outgoing = practice.IDS[15]
    sale_price = example.price(outgoing, day)
    held = account_at(example, signal, "E", {outgoing: 10})
    sale_ok = [order(outgoing, 10, -10, sale_price, True)]
    sale_failed = [order(outgoing, 10, -10, sale_price + 1, True)]
    oversell = [order(outgoing, 10, -11, sale_price, True)]
    sale_request = close_request(example, signal, day, held, sale_ok)
    cases["exit_at_limit"] = verified_call(process, sale_request)
    cases["exit_one_cent_outside"] = verified_call(process, close_request(example, signal, day, held, sale_failed))
    cases["sell_more_than_held"] = verified_call(process, close_request(example, signal, day, held, oversell))
    cases["missing_settlement_for_sale"] = verified_call(process, {**sale_request, "settlement": []})
    cases["wrong_account_owner"] = verified_call(process, {**sale_request, "model": "C"})

    def enter_session(account, session, orders, market_call=None):
        fields = common_fields(example, signal, session, account)
        actions, prices = example.session(signal, session)
        income = verified_call(rights, {"op": "rights", **fields, **actions})
        market = market_call or verified_call(process, close_request(example, signal, session, account, orders, prices))
        if income["response"]["status"] != "OK" or market["response"]["status"] != "OK":
            raise ValueError(f"{session}/SYNTHETIC_INPUT_REJECTED")
        ledger = verified_call(advance, {"op": "advance", **fields, "orders": orders,
                                         "income": income["response"], "market": market["response"]})
        if ledger["response"]["status"] != "OK":
            raise ValueError(f"{session}/SYNTHETIC_LEDGER_REJECTED")
        return {"date": session, "rights": income, "close": market, "advance": ledger}

    sold = enter_session(held, day, sale_ok, cases["exit_at_limit"])
    refused = enter_session(held, day, sale_failed, cases["exit_one_cent_outside"])
    chain = [sold]
    for session in (next_day, payout, release):
        after = chain[-1]["advance"]["response"]["account"]
        chain.append(enter_session(after, session, []))

    ledger_rows = []
    for case, steps in (("EXIT_AT_LIMIT", chain), ("EXIT_REFUSED", [refused])):
        for step in steps:
            settlement = step["advance"]["response"]
            account = settlement["account"]
            ledger_rows.append({
                "case": case, "date": step["date"], "model": account["model"], "security_id": outgoing,
                "cash_micro": account["cash_micro"], "rights_micro": sum(row["amount_micro"] for row in account["rights"]),
                "unsettled_micro": sum(row["amount_micro"] for row in account["unsettled"]),
                "stock_shares": account["stock"].get(outgoing, 0), "price_micro": settlement["price_micro"],
                "earned_micro": settlement["earned_micro"], "paid_micro": settlement["paid_micro"],
                "fees_micro": settlement["cost_micro"], "unfilled_exits": " ".join(settlement["unfilled_exits"]),
                "nav_micro": account["nav_micro"],
            })
    return {
        "scope": "SYNTHETIC_ONLY", "cases": cases, "rights_sale_chain": chain,
        "rights_when_exit_refused": refused, "ledger": ledger_rows,
    }
