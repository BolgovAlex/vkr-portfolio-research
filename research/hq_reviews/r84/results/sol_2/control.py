"""Авторские двойники R84. Штатный учет выполняет day из R83"""

from bisect import bisect_right
from decimal import Decimal
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location

from driver import CENT_MICRO, kit


FEE = 3
SHARES = {"H": ((0, 1200), (15, 1000)), "B": ((2, 600), (15, 100)), "M": ((1, 400),)}


@lru_cache(maxsize=1)
def accepted_day(root):
    path = root / "research/hq_reviews/r83/results/sol_2/adapter.py"
    spec = spec_from_file_location("r84_control_r83_day", path)
    adapter = module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter.process


def refusal(status, key, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


class Control:
    def __init__(self, root, calendar, refuse_exit=None):
        self.day = accepted_day(root)
        self.trading = [row["date"] for row in calendar if row["trading"] == "1"]
        self.settlement = [row["date"] for row in calendar if row["settlement"] == "1"]
        self.refuse_exit = refuse_exit
        self.trace = []

    def __call__(self, request):
        op = request["op"]
        self.trace.append((op, request["date"], request["signal"]))
        return getattr(self, op)(request)

    @staticmethod
    def decide(request):
        active = request["active"]
        chosen = {active[index]: qty for index, qty in SHARES[request["model"]]}
        keys = [*active, *(code for code in request["account"]["stock"] if code not in active)]
        targets = {code: {"shares": chosen.get(code, 0), "rule": "CELL"} for code in keys}
        return dict(status="OK", request_sha256=kit.digest(request), targets=targets,
                    proof={"label": "TEST_DOUBLE"})

    def packet(self, request):
        stock = request["account"]["stock"]
        reserve = 0
        orders = []
        for code, target in request["targets"].items():
            held = stock.get(code, 0)
            change = target["shares"] - held
            if change == 0:
                continue
            required = code not in request["active"]
            limit = 1050 if change > 0 else 950
            if required and code == self.refuse_exit:
                limit = 1001
            orders.append(dict(security_id=code, held=held, change=change, limit_cents=limit,
                               required_exit=required))
            reserve += max(change, 0) * limit * (CENT_MICRO + FEE)
        if reserve > request["account"]["cash_micro"]:
            return refusal("STOP", "reserve_micro", "Недостаточно кассы для пробного пакета")
        return dict(status="OK", orders=orders, reserve_micro=reserve)

    def rights(self, request):
        when = request["date"]
        held = request["account"]["stock"]
        earned = []
        for event in request["events"]:
            code = event["security_id"]
            qty = held.get(code, 0)
            if qty == 0:
                continue
            if event["status"] != "CONDITIONAL" or not event["cash_usd"]:
                return refusal("UNKNOWN", f"events/{code}", "Неизвестна ставка учебного права")
            amount = Decimal(event["cash_usd"]) * qty * 1_000_000
            assert amount == int(amount)
            earned.append(dict(security_id=code, origin=when, planned=event["scheduled"],
                               amount_micro=int(amount)))
        paid, rights = [], []
        for item in [*request["account"]["rights"], *earned]:
            is_due = item["planned"] != "OUTSIDE" and item["planned"] <= when
            (paid if is_due else rights).append(item)
        return dict(status="OK", rights=rights, earned=earned, paid=paid,
                    earned_micro=sum(item["amount_micro"] for item in earned),
                    paid_micro=sum(item["amount_micro"] for item in paid))

    def close(self, request):
        orders = request["orders"]
        prices = request["prices_cents"]
        necessary = request["account"]["stock"].keys() | {order["security_id"] for order in orders}
        missing = necessary - prices.keys()
        if missing:
            return refusal("UNKNOWN", f"close/prices_cents/{min(missing)}", "Нет цены нужного выпуска")
        fills = []
        for order in orders:
            code = order["security_id"]
            price = prices[code]
            change = order["change"]
            filled = change if (price - order["limit_cents"]) * change <= 0 else 0
            release = None
            if filled < 0:
                due_index = bisect_right(self.settlement, request["date"]) + 1
                release = "OUTSIDE"
                if due_index < len(self.settlement):
                    due = self.settlement[due_index]
                    first_open = bisect_right(self.trading, due)
                    if first_open < len(self.trading):
                        release = self.trading[first_open]
            fills.append(dict(security_id=code, change=change, filled=filled, price_cents=price,
                              fee_micro=FEE * abs(filled) * price, required_exit=order["required_exit"],
                              release=release))
        return dict(status="OK", prices_cents=prices, fills=fills)


def first_session_cut(case, trading):
    first = trading[1]
    signal = trading[0]
    return dict(case, through=first, sessions={first: case["sessions"][first]},
                signals={signal: case["signals"][signal]})


def remove_needed_price(case, when, code):
    observation = case["sessions"][when]
    prices = {key: value for key, value in observation["prices_cents"].items() if key != code}
    return dict(case, sessions=case["sessions"] | {when: dict(observation, prices_cents=prices)})
