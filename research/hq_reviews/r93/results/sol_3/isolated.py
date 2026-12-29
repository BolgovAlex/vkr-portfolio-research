"""Датированная проба одной акции ZZ0000016 и короткие тестовые состояния."""

from collections import Counter
from hashlib import sha256
import importlib.util
import sys

from analysis import R92
from pairing import OUTSIDE, UNKNOWN, require


SID = "CUSIP.ZZ0000016"
MICRO = R92.MICRO
CENT = R92.CENT_MICRO


def load_adapter(root):
    path = root / "research/hq_reviews/r83/results/sol_3/adapter.py"
    source_pin = "7696bfe4aa1aa2beb612293c707e2d2c2e5b862d6a6a754c0e2b3c671cedeb99"
    require(path.is_file() and sha256(path.read_bytes()).hexdigest() == source_pin,
            "r83/sol_3", "ADAPTER_HASH_MISMATCH")
    name = "_r93_sol3_pinned_r83_adapter"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def account(model, day, cash, stock, marks, rights=(), sales=()):
    return {
        "model": model, "date": day, "stock": stock, "marks_cents": marks,
        "cash_micro": cash, "rights": list(rights), "unsettled": list(sales),
        "nav_micro": cash + sum(q * marks[sid] * CENT for sid, q in stock.items())
        + sum(row["amount_micro"] for row in (*rights, *sales)),
    }


def request(year, day, obs, calendar, before):
    counts = Counter()
    for event in obs["events"]:
        counts[event["security_id"]] += int(event["rows"])
    return {
        "op": "rights", "synthetic": True, "year": year, "model": before["model"],
        "signal": obs["signal"], "date": day, "calendar": calendar, "account": before,
        "ids": obs["ids"], "events": obs["events"], "coverage": {sid: counts[sid] for sid in obs["ids"]},
    }


def _rights(adapter, req):
    answer = adapter.process(req)
    if answer["status"] != "OK":
        issue = answer["issues"][0]
        require(False, issue["key"], issue["reason"], answer["status"])
    return answer


def trace_first_right(case, calendar_rows, adapter):
    year = case["year"]
    calendar = R92.Calendar(year, calendar_rows)
    require(case["label"] == "SYNTHETIC", year, "EXPECTED_SYNTHETIC_CASE")
    first = next((e for d in calendar.sessions for e in case["sessions"][d]["events"]
                  if e["security_id"] == SID and e["kind"] == "dividends"), None)
    require(first is not None, year, "FIRST_SID16_DIVIDEND_MISSING", UNKNOWN)
    day = first["date"]
    require(day in calendar.signals, f"{year}/{day}/{SID}", "FIRST_RIGHT_NOT_ON_SIGNAL")
    index = calendar.sessions.index(day)
    require(index > 0, f"{year}/{day}/{SID}", "EXAMPLE_REQUIRES_A_PREVIOUS_CLOSE")
    prior = calendar.sessions[index - 1]
    obs = case["sessions"][day]
    planned, rate = adapter.event_terms(first, year, f"{year}/{day}/{SID}")
    pay = calendar.pay_close(planned, day, SID)
    opening = calendar.strictly_after(calendar.sessions, pay)
    signal = calendar.strictly_after(calendar.signals, pay)
    earliest_exec = case["signals"][calendar.start]["next_session"]
    old_mark = case["sessions"][prior]["prices_cents"][SID]
    price = obs["prices_cents"][SID]
    cash = 100_000 * MICRO - old_mark * CENT
    incoming = account("H", prior, cash, {SID: 1}, {SID: old_mark})
    no_position = account("M", prior, 100_000 * MICRO, {}, {})
    with_share = _rights(adapter, request(year, day, obs, calendar_rows, incoming))
    without = _rights(adapter, request(year, day, obs, calendar_rows, no_position))
    require(with_share["earned_micro"] == rate and len(with_share["earned"]) == 1
            and not without["earned"] and not with_share["paid"], f"{year}/{day}", "ISOLATED_EARNED_RIGHT_MISMATCH")
    require(pay == calendar.strictly_after(calendar.sessions, day) and opening != OUTSIDE and signal != OUTSIDE,
            f"{year}/{day}", "ISOLATED_FIRST_PAYMENT_CALENDAR_CHANGED")
    claim = with_share["rights"][0]
    net_sale = price * (CENT - 3)
    fee = 3 * price
    sale_queue = [{"security_id": SID, "origin": day, "release": calendar.sales_open(day), "amount_micro": net_sale}]
    rows = []
    for scenario, retained in (("HOLD_ONE", True), ("SELL_ONE_AFTER_RIGHT", False)):
        stock = {SID: 1} if retained else {}
        marks = {SID: price} if retained else {}
        other = [] if retained else sale_queue
        after_ex = account("H", day, cash, stock, marks, [claim], other)
        paid = _rights(adapter, request(year, pay, case["sessions"][pay], calendar_rows, after_ex))
        require(paid["paid"] == [claim] and not paid["rights"] and not paid["earned"],
                f"{year}/{pay}/{scenario}", "ISOLATED_PAYMENT_RIGHT_CHANGED")
        stages = (
            ("ENTITLEMENT_AND_SIGNAL_CLOSE", day, rate, 0, 0, rate, 0),
            ("PAYMENT_DAY_OPEN", pay, rate, 0, 0, 0, 0),
            ("PLAN_CLOSE", pay, 0, rate, 0, 0, rate),
            ("FIRST_AVAILABLE_OPEN", opening, 0, rate, rate, 0, 0),
            ("FIRST_ELIGIBLE_SIGNAL", signal, 0, rate, rate, 0, 0),
        )
        for stage, stamp, claim_now, booked, available, nav_delta, cash_delta in stages:
            rows.append({
                "year": year, "scenario": scenario, "security_id": SID, "origin": day, "date": stamp, "stage": stage,
                "quantity_after_origin_close": int(retained), "open_right_micro": claim_now,
                "booked_cash_from_right_micro": booked, "available_cash_from_right_micro": available,
                "nav_change_from_right_micro": nav_delta, "cash_change_from_right_micro": cash_delta,
                "nav_contribution_micro": claim_now + booked, "model_pay_close": pay, "model_available_open": opening,
                "first_eligible_signal": signal, "earliest_possible_first_execution": earliest_exec,
                "sale_fee_micro": 0 if retained else fee, "net_sale_excluded_from_right_micro": 0 if retained else net_sale,
                "sale_cash_open": OUTSIDE if retained else sale_queue[0]["release"], "actual_spendability": UNKNOWN,
            })
    return rows


def pair_fixture(case, calendar, adapter, model):
    """Четыре коротких дня, ручные количества проверяют сборку, без решения."""
    require(model in ("H", "M"), "fixture", "UNEXPECTED_FIXTURE_MODEL")
    year = case["year"]
    signal = min(case["signals"])
    days = sorted(case["sessions"])[:4]
    cal = R92.Calendar(year, calendar)
    core, only_h, only_m = (f"CUSIP.ZZ{i:07d}" for i in (1, 2, 3))
    target = {core: 2, only_h: 1} if model == "H" else {core: 1, only_m: 1}
    initial = account(model, signal, 100_000 * MICRO, {}, {})
    before = initial
    entries = []
    for i, d in enumerate(days):
        source = case["sessions"][d]
        events = [{
            "year": year, "signal": signal, "date": d, "security_id": sid, "trading": "1",
            "kind": "dividends", "rows": "1", "status": "CONDITIONAL", "cash_usd": amount,
            "ratio": "", "scheduled": planned,
        } for sid, amount, planned in
            ((core, "0.25", d), (only_h, "0.125", days[2]), (only_m, "0", d))] if i == 1 else []
        obs = {**source, "events": events}
        actions = _rights(adapter, request(year, d, obs, calendar, before))
        changes = target if not i else ({core: -2} if i == 1 and model == "H" else {})
        stock = dict(before["stock"])
        orders, fills = [], []
        queue = list(before["unsettled"])
        debit = fees = 0
        for sid, qty in sorted(changes.items()):
            price = obs["prices_cents"][sid]
            fee = 3 * abs(qty) * price
            release = cal.sales_open(d) if qty < 0 else None
            orders.append({"security_id": sid, "held": stock.get(sid, 0), "change": qty,
                           "limit_cents": price, "required_exit": False})
            fills.append({"security_id": sid, "change": qty, "filled": qty, "price_cents": price,
                          "release": release, "required_exit": False, "fee_micro": fee})
            fees += fee
            stock[sid] = stock.get(sid, 0) + qty
            if qty > 0:
                debit += qty * price * CENT + fee
            else:
                queue.append({"security_id": sid, "origin": d, "release": release,
                              "amount_micro": -qty * price * CENT - fee})
        closing = {sid: qty for sid, qty in stock.items() if qty}
        prices = {sid: obs["prices_cents"][sid] for sid in before["stock"].keys() | changes.keys()}
        released = sum(r["amount_micro"] for r in queue if r["release"] == d)
        queue = [r for r in queue if r["release"] != d]
        after = account(model, d, before["cash_micro"] + released - debit + actions["paid_micro"],
                        closing, {sid: prices[sid] for sid in closing}, actions["rights"], queue)
        after["paid_at_close"] = actions["paid"]
        entries.append({
            "date": d, "signal": signal, "observation": obs,
            "decision": {"status": "OK", "isolated_test_double": True} if not i else None,
            "orders": orders, "reserve_micro": debit, "actions": actions,
            "close": {"status": "OK", "prices_cents": prices, "fills": fills},
            "day": {"status": "OK", "account": after, "released_micro": released, "fees_micro": fees,
                    "failed_exits": []},
        })
        before = after
    return {
        "year": year, "model": model, "initial": initial, "calendar": calendar, "days": entries,
        "status": "OK", "issues": [], "prefix": True, "available_through": days[-1],
        "fixture": "ISOLATED_NO_STRATEGY",
    }
