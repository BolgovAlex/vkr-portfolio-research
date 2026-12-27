from copy import deepcopy

from adapter import CENT, FEE_BP, MODELS


A, B, NEW = "SYN.A", "SYN.B", "SYN.NEW"
START, SECOND, THIRD = "2031-02-03", "2031-02-05", "2031-02-12"
SALE, PAYMENT, T2, RELEASE = "2031-02-06", "2031-02-07", "2031-02-10", "2031-02-11"
END = "2031-02-14"
WINDOWS = (
    (START, ["2031-02-04", SECOND]),
    (SECOND, [SALE, PAYMENT, T2, RELEASE, THIRD]),
    (THIRD, ["2031-02-13", END]),
)


def slots(path):
    offset = 0 if path == "nominal" else 9
    return [{"path": path, "model": model, "signal": signal, "days": days.copy(),
             "slot": offset + 3 * index + pos + 1, "authorization": "SYNTHETIC_ONLY"}
            for index, (signal, days) in enumerate(WINDOWS) for pos, model in enumerate(MODELS)]


def failure(status, key, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


class Fixture:
    def __init__(self, path, case="baseline"):
        self.path, self.case = path, case
        self.calls = []

    def __call__(self, request):
        assert request["path"] == self.path
        assert request["account"]["model"] == request["model"]
        operation, model, date = (request[key] for key in ("op", "model", "date"))
        self.calls.append((operation, model, date))
        if operation == "decision":
            if self.case == "second_package_stop" and date == SECOND and model == "B":
                return failure("STOP", f"{self.path}/B/{date}/decision/evidence", "Искусственное свидетельство отклонено")
            return self.decision(request)
        if self.case == "mid_day_unknown" and date == SALE and model == "B":
            return failure("UNKNOWN", f"{self.path}/B/{date}/market/{B}", "Искусственная цена отсутствует")
        return self.session(request)

    def decision(self, request):
        model, signal, account = request["model"], request["date"], request["account"]
        stock = account["stock"]
        cash = account["cash_micro"]
        marks = dict(account["marks_cents"])
        if signal == START:
            proposal = {"H": {A: 800}, "B": {B: 50}, "M": {A: 20}}[model]
            marks = {i: 9524 if i == A else 10000 for i in proposal}
        elif signal == SECOND:
            proposal = {"H": {A: 0, NEW: 950}, "B": {B: 0}, "M": stock}[model]
            if model == "H":
                marks[NEW] = 10000
                if self.case == "early_sale_reserve":
                    cash += 800 * 9500 * (CENT - FEE_BP)
                if self.case == "different_target":
                    proposal[NEW] = 951
        else:
            proposal = stock
        targets, orders = {}, []
        reserve = 0
        for security, goal in sorted(proposal.items()):
            held = stock.get(security, 0)
            targets[security] = {"shares": goal, "rule": "HOLD" if goal == held and held else "CELL"}
            change = goal - held
            mark = marks[security]
            if change > 0:
                limit = mark * 105 // 100
                unit = limit * (CENT + FEE_BP)
                change = min(change, (cash - reserve) // unit)
                reserve += change * unit
            else:
                limit = (mark * 95 + 99) // 100
            if change:
                orders.append({"security_id": security, "held": held, "change": change, "limit_cents": limit,
                               "required_exit": self.case == "mandatory_exit" and security == B and change < 0})
        answer = {"status": "OK", "targets": targets, "orders": orders, "reserve_micro": reserve,
                  "marks_cents": {i: marks[i] for i in proposal}, "evidence": {}}
        if self.case == "missing_signal_mark":
            answer.pop("marks_cents")
        return answer

    def session(self, request):
        when, model = request["date"], request["model"]
        prior = request["account"]
        first_date = WINDOWS[0][1][0]
        price_a = 9900 if when == first_date else 10000 if when == SECOND else 9500
        if self.case == "different_price" and when == END:
            price_a += 1
        known = {A: price_a, B: 10000 if when < SALE else 9400, NEW: 10000}
        if self.case == "inconsistent_price" and when == SALE and model == "M":
            known[A] -= 1
        order_ids = {row["security_id"] for row in request["orders"]}
        prices = {i: known[i] for i in sorted(order_ids | prior["stock"].keys())}
        stock = dict(prior["stock"])
        pending = [row for row in prior["unsettled"] if row["release"] != when]
        cash = prior["cash_micro"] + sum(row["amount_micro"] for row in prior["unsettled"] if row["release"] == when)
        earned = []
        if when == SECOND and A in stock:
            planned = "2031-02-08" if self.case == "different_right" else PAYMENT
            earned = [{"security_id": A, "origin": when, "planned": planned, "amount_micro": stock[A] * 250_000}]
        open_rights = prior["rights"] + earned
        paid = [row for row in open_rights if row["planned"] <= when]
        rights = [row for row in open_rights if row not in paid]
        earned_cash = sum(row["amount_micro"] for row in earned)
        paid_cash = sum(row["amount_micro"] for row in paid)
        fills, exits = [], []
        cost = turnover = 0
        for order in request["orders"]:
            security, change = order["security_id"], order["change"]
            price = prices[security]
            fills_qty = change if (price - order["limit_cents"]) * change <= 0 else 0
            fee = abs(fills_qty) * price * FEE_BP
            nominal = abs(fills_qty) * price * CENT
            cost += fee
            turnover += nominal
            release = {"different_release": THIRD, "out_of_session_release": "2031-02-08"}.get(self.case, RELEASE)
            if fills_qty > 0:
                cash -= nominal + fee
            elif fills_qty < 0:
                proceeds = nominal - fee
                if self.case == "early_sale_credit":
                    cash += proceeds
                else:
                    pending.append({"security_id": security, "origin": when, "release": release, "amount_micro": proceeds})
            held = stock.get(security, 0) + fills_qty
            if held:
                stock[security] = held
            else:
                stock.pop(security, None)
            if order["required_exit"] and not fills_qty:
                exits.append(security)
            fills.append({"security_id": security, "change": change, "filled": fills_qty,
                          "price_cents": price, "fee_micro": fee, "required_exit": order["required_exit"],
                          "release": release if fills_qty < 0 else None})
        cash += paid_cash
        values = {i: stock[i] * prices[i] * CENT for i in stock}
        equity = sum(values.values())
        nav = cash + equity + sum(row["amount_micro"] for row in pending + rights)
        return {
            "status": "OK",
            "income": {"status": "OK", "rights": rights, "earned": earned, "paid": paid,
                       "earned_micro": earned_cash, "paid_micro": paid_cash},
            "market": {"status": "OK", "prices_cents": prices, "fills": fills},
            "advance": {
                "status": "OK",
                "account": {"model": model, "date": when, "cash_micro": cash, "unsettled": pending,
                            "rights": rights, "stock": stock, "marks_cents": {i: prices[i] for i in stock},
                            "nav_micro": nav},
                "price_micro": sum(q * (prices[i] - prior["marks_cents"][i]) * CENT for i, q in prior["stock"].items()),
                "earned_micro": earned_cash, "paid_micro": paid_cash, "cost_micro": cost, "turnover_micro": turnover,
                "stock_over_80": 5 * equity > 4 * nav, "issues_over_10": sorted(i for i, v in values.items() if 10 * v > nav),
                "unfilled_exits": sorted(exits),
                "continuation": (failure("STOP", f"{when}/{exits[0]}", "Не состоялся обязательный выход")
                                 if exits else {"status": "OK", "issues": []}),
            },
        }
