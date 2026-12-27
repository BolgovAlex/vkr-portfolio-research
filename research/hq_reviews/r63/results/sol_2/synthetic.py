from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction

from adapter import digest, verify_journal, walk


START = "2037-01-02"
SCOPE = "SYNTHETIC_ONLY"
A, B, EXIT, NEW = "SYN.A", "SYN.B", "SYN.X", "SYN.NEW"
DUMMIES = tuple(f"SYN.{i:02d}" for i in range(1, 14))
CENT, FEE = 10_000, 3


def trading_days():
    day = date.fromisoformat(START)
    days = []
    while len(days) < 252:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days.append(day.isoformat())
    return tuple(days)


DAYS = trading_days()


def windows(widths=(21,) * 12):
    groups, offset, signal = [], 0, START
    for width in widths:
        days = list(DAYS[offset:offset + width])
        groups.append({"signal": signal, "days": days})
        signal, offset = days[-1], offset + width
    return groups


def refusal(status, key, reason, **other):
    return {"status": status, "issues": [{"key": key, "reason": reason}], **other}


class Fixture:
    def __init__(self, model, schedule, fault=None):
        self.model, self.fault = model, fault
        self.signals = [w["signal"] for w in schedule]
        self.execution = [w["days"][0] for w in schedule]
        self.gap_day = schedule[1]["days"][-1]
        self.log, self.calls = [], []
        self.own = None
        self.saved_signal = None

    def save(self, row):
        self.log.append(row)
        if row["kind"] == "decision":
            self.saved_signal = row["signal"]
        if row["kind"] == "session":
            self.own = deepcopy(row["response"]["advance"]["account"])

    def price(self, security, when):
        if security == A:
            if self.fault == "future_price" and when == self.execution[0]:
                return 10_001
            return 10_200 if when >= self.execution[1] else 10_000
        if security == B:
            return 10_600 if when == self.execution[1] else 10_000
        if security == EXIT:
            if when == self.execution[2] and self.fault == "required_exit":
                return 7_599
            return 7_800 if when >= self.execution[2] else 8_000
        return 1_000_000

    def decision(self, request):
        assert set(request) == {"model", "signal", "account"}
        account, signal = request["account"], request["signal"]
        assert request["model"] == account["model"] == self.model and account["date"] == signal
        assert self.own is None or account == self.own
        self.calls.append(("decision", signal))
        window = self.signals.index(signal)
        active = {A, B, EXIT if window < 2 else NEW, *DUMMIES}
        held = account["stock"]
        goals = {i: 0 for i in active | held.keys()}
        if self.model == "E":
            goals.update({A: (40 if window == 0 else 45), B: (0 if window == 0 else 10)})
            if window < 2:
                goals[EXIT] = 20
        reserve = 0
        turnover = 0
        targets, orders = {}, []
        for security, goal in sorted(goals.items()):
            quantity = held.get(security, 0)
            targets[security] = {"shares": goal, "rule": "HOLD" if quantity == goal and goal else "CELL"}
            change = goal - quantity
            if not change:
                continue
            cents = self.price(security, signal)
            limit = cents * 105 // 100 if change > 0 else (cents * 95 + 99) // 100
            reserve += max(change, 0) * limit * (CENT + FEE)
            turnover += abs(change) * cents * CENT
            orders.append({"security_id": security, "held": quantity, "change": change, "limit_cents": limit,
                           "required_exit": security not in active})
        if window == 2 and self.fault == "missing_exit_in_packet":
            orders = [r for r in orders if r["security_id"] != EXIT]
        ratio = Fraction(turnover, account["nav_micro"])
        return {"status": "OK", "targets": targets, "orders": orders, "reserve_micro": reserve,
                "evidence": {"scope": SCOPE, "capital_ratio": str(1 - Fraction(FEE, 10_000) * ratio),
                             "turnover_ratio": str(ratio)}}

    def session(self, request):
        assert set(request) == {"op", "model", "date", "signal", "account", "orders"} and request["op"] == "session"
        account, when, signal = request["account"], request["date"], request["signal"]
        assert self.model == request["model"] == account["model"]
        assert signal == self.saved_signal and self.log[-1]["kind"] in ("decision", "session")
        assert self.own is None or account == self.own
        self.calls.append(("session", when))
        if self.fault == "delete_order_and_fill" and when == self.execution[0]:
            request["orders"].clear()
        positions = dict(account["stock"])
        needed = positions.keys() | {o["security_id"] for o in request["orders"]}
        prices = {i: self.price(i, when) for i in sorted(needed)}
        market = {"status": "OK", "prices_cents": prices, "fills": []}
        cash = account["cash_micro"]
        pending = []
        for sale in account["unsettled"]:
            if sale["release"] == when:
                cash += sale["amount_micro"]
            else:
                pending.append(sale)
        earned = []
        if when == self.execution[1]:
            earned.append({"security_id": A, "origin": when, "planned": when,
                           "amount_micro": positions.get(A, 0) * 500_000})
        all_rights = account["rights"] + earned
        paid = [row for row in all_rights if row["planned"] <= when]
        rights = [row for row in all_rights if row["planned"] > when]
        earned_micro = sum(row["amount_micro"] for row in earned)
        paid_micro = sum(row["amount_micro"] for row in paid)
        cost = turnover = 0
        unfilled_exits = []
        for order in request["orders"]:
            security, change = order["security_id"], order["change"]
            price = prices[security]
            filled = change if (price - order["limit_cents"]) * change <= 0 else 0
            gross = abs(filled) * price * CENT
            fee = abs(filled) * price * FEE
            release = DAYS[DAYS.index(when) + 3] if filled < 0 else None
            cost += fee
            turnover += gross
            if filled < 0:
                pending.append({"security_id": security, "origin": when, "release": release, "amount_micro": gross - fee})
            elif filled > 0:
                cash -= gross + fee
            elif order["required_exit"]:
                unfilled_exits.append(security)
            quantity = positions.get(security, 0) + filled
            if quantity:
                positions[security] = quantity
            else:
                positions.pop(security, None)
            market["fills"].append({"security_id": security, "change": change, "filled": filled, "price_cents": price,
                                    "fee_micro": fee, "required_exit": order["required_exit"], "release": release})
        cash += paid_micro
        values = {i: q * prices[i] * CENT for i, q in positions.items()}
        equity = sum(values.values())
        nav = cash + equity + sum(row["amount_micro"] for row in pending + rights)
        ending = {"model": self.model, "date": when, "cash_micro": cash, "unsettled": pending, "rights": rights,
                  "stock": positions, "marks_cents": {i: prices[i] for i in positions}, "nav_micro": nav}
        advance = {"status": "OK", "account": ending, "price_micro": sum(
            q * (prices[i] - account["marks_cents"][i]) * CENT for i, q in account["stock"].items()),
            "earned_micro": earned_micro, "paid_micro": paid_micro, "cost_micro": cost, "turnover_micro": turnover,
            "stock_over_80": 5 * equity > 4 * nav, "issues_over_10": sorted(i for i, v in values.items() if 10 * v > nav),
            "unfilled_exits": sorted(unfilled_exits)}
        if self.fault == "foreign_account" and when == self.execution[0]:
            ending["model"] = "C" if self.model == "E" else "E"
        if self.fault == "price_gap" and when == self.gap_day:
            market["prices_cents"].pop(EXIT)
        if self.fault == "incomplete" and when == self.gap_day:
            return refusal("UNKNOWN", f"{self.model}/{when}/income", "Отсутствует искусственный поток прав", market=market)
        income = {"status": "OK", "earned": earned, "paid": paid, "rights": rights, "earned_micro": earned_micro,
                  "paid_micro": paid_micro}
        return {"status": "OK", "advance": advance, "market": market, "income": income}


def simulate(model, schedule, fault=None):
    toy = Fixture(model, schedule, fault)
    result = walk(model, schedule, toy.decision, toy.session, toy.save)
    checked = verify_journal(model, schedule, toy.log, result["journal_sha256"])
    assert checked["status"] == "OK" and checked["walk_status"] == result["status"], checked
    assert all(checked[k] == result[k] for k in ("account", "last_common", "decisions", "transitions", "journal_sha256"))
    return result, toy


def event(toy, kind, when):
    return next(row for row in toy.log if row["kind"] == kind and row["date"] == when)


def reseal(rows):
    previous = "0" * 64
    for row in rows:
        row["previous_sha256"] = previous
        row["sha256"] = previous = digest({k: v for k, v in row.items() if k != "sha256"})
    return previous
