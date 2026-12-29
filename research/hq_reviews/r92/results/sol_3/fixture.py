"""Пять вручную заданных сессий для проверки проводок, вне общей цепочки."""

from analysis import CENT_MICRO, MICRO, OUTSIDE, _require
from isolated import initial_account, rights_request


SID = "CUSIP.ZZ0000001"


def _event(year, signal, day, pay, rate):
    return {
        "year": year, "signal": signal, "date": day, "security_id": SID, "trading": "1",
        "kind": "dividends", "rows": "1", "status": "CONDITIONAL", "cash_usd": rate,
        "ratio": "", "scheduled": pay,
    }


def example(case, calendar, adapter, *, unfilled=False, rate="0.25", pay_outside=False):
    year = case["year"]
    signal = min(case["signals"])
    dates = sorted(case["sessions"])[:5]
    pay = OUTSIDE if pay_outside else dates[2]
    start = initial_account(signal)
    prior = start
    entries = []
    for i, day in enumerate(dates):
        source = case["sessions"][day]
        price = source["prices_cents"][SID]
        events = [_event(year, signal, day, pay, rate)] if i == 1 else []
        observation = {**source, "events": events}
        actions = adapter.process(rights_request(year, day, observation, calendar, prior))
        _require(actions["status"] == "OK", f"{year}/{day}", "ISOLATED_RIGHTS_FIXTURE_REFUSED")

        orders, fills, failed = [], [], []
        queue = list(prior["unsettled"])
        equity = dict(prior["stock"])
        cash, fees, debit = prior["cash_micro"], 0, 0
        if i in (0, 1):
            change = 100 if i == 0 else -100
            required = i == 1
            hold = 0 if i == 0 else 100
            filled = 0 if unfilled and required else change
            limit = price + 1 if unfilled and required else price
            release = dates[4] if filled < 0 else None
            fees = 3 * price * abs(filled)
            orders = [{"security_id": SID, "held": hold, "change": change, "limit_cents": limit,
                       "required_exit": required}]
            fills = [{"security_id": SID, "change": change, "filled": filled, "price_cents": price,
                      "release": release, "required_exit": required, "fee_micro": fees}]
            if filled > 0:
                debit = filled * price * CENT_MICRO + fees
                equity[SID] = filled
            elif filled < 0:
                equity.pop(SID)
                queue.append({"security_id": SID, "origin": day, "release": release,
                              "amount_micro": -filled * price * CENT_MICRO - fees})
            else:
                failed.append(SID)
        released = sum(r["amount_micro"] for r in queue if r["release"] == day)
        queue = [r for r in queue if r["release"] != day]
        cash += released + actions["paid_micro"] - debit
        marks = {sid: price for sid in equity}
        nav = cash + sum(r["amount_micro"] for r in queue + actions["rights"])
        nav += sum(q * marks[sid] * CENT_MICRO for sid, q in equity.items())
        account = {
            "model": "H", "date": day, "cash_micro": cash, "nav_micro": nav,
            "stock": equity, "marks_cents": marks, "unsettled": queue, "rights": actions["rights"],
            "paid_at_close": actions["paid"],
        }
        close_prices = {SID: price} if orders or prior["stock"] else {}
        entries.append({
            "date": day, "signal": signal, "observation": observation,
            "decision": {"status": "OK", "isolated_test_double": True} if i == 0 else None,
            "orders": orders, "reserve_micro": debit, "actions": actions,
            "close": {"status": "OK", "prices_cents": close_prices, "fills": fills},
            "day": {"status": "OK", "account": account, "released_micro": released,
                    "fees_micro": fees, "failed_exits": failed},
        })
        prior = account
    return {"status": "OK", "issues": [], "year": year, "model": "H", "calendar": calendar,
            "prefix": True, "initial": start, "days": entries, "fixture": "ISOLATED_NO_STRATEGY"}
