from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import adapter


START, FIRST, SECOND, SALE, END = ("2032-02-02", "2032-02-03", "2032-02-04", "2032-02-05", "2032-02-06")
RELEASE = "2032-02-10"
SESSIONS = (START, FIRST, SECOND, SALE, END)
WINDOWS = ((START, [FIRST, SECOND]), (SECOND, [SALE, END]))
SECURITY = {"H": "SYN.A", "B": "SYN.A", "M": "SYN.C"}
MARKS = {
    START: {"SYN.A": 10_000, "SYN.C": 10_000},
    FIRST: {"SYN.A": 10_000, "SYN.C": 9_900},
    SECOND: {"SYN.A": 12_500, "SYN.C": 10_100},
    SALE: {"SYN.A": 12_400, "SYN.C": 10_000},
    END: {"SYN.A": 12_420, "SYN.C": 10_100},
}
MOCK_EVIDENCE = "synthetic_witness.json"
MOCK_INPUT = "synthetic_request.json"
MOCK_COMMAND = "synthetic_command.txt"
SCOPE = "SYNTHETIC_ONLY"


def schedule(path):
    offset = 0 if path == "nominal" else 6
    return [{"path": path, "slot": offset + 3 * index + order + 1, "model": model,
             "signal": signal, "days": days.copy(), "authorization": SCOPE}
            for index, (signal, days) in enumerate(WINDOWS) for order, model in enumerate(adapter.MODELS)]


def opening_request(path="nominal", model="H"):
    return {"op": "decision", "path": path, "slot": next(s["slot"] for s in schedule(path) if s["model"] == model),
            "model": model, "date": START, "account": {
                "model": model, "date": START, "cash_micro": 100_000_000_000, "nav_micro": 100_000_000_000,
                "unsettled": [], "rights": [], "stock": {}, "marks_cents": {},
            }}


def usd(amount, unit):
    return str(Fraction(amount, unit))


def refusal(status, key, reason):
    return {"status": status, "issues": [{"key": key, "reason": reason}]}


class FixtureData:
    def __init__(self, path, advance=None):
        self.path, self.advance = path, advance
        self.input_accounts = []
        self.packet_accounts = []
        self.session_calls = []

    def inputs(self, account):
        self.input_accounts.append(deepcopy(account))
        model, signal = account["model"], account["date"]
        security = SECURITY[model]
        market = usd(MARKS[signal][security], 100)
        row = {"signal": signal, "security_id": security, "mark_usd": market}
        return {
            "op": "stage", "model": model, "date": signal, "forecast": {"scope": SCOPE},
            "matrix_sha256": {"separate": "synthetic", "once": "synthetic"},
            "state": {"model": model, "signal": signal, "nav_usd": usd(account["nav_micro"], 1_000_000),
                      "settled_usd": usd(account["cash_micro"], 1_000_000), "unsettled_usd": "0", "rights_usd": "0"},
            "holdings": [{**row, "model": model, "held_shares": str(account["stock"].get(security, 0))}],
            "quotes": [{**row, "active": "1"}],
        }

    def portfolio(self, account, targets):
        self.packet_accounts.append(deepcopy(account))
        model, signal = account["model"], account["date"]
        security = SECURITY[model]
        held = account["stock"].get(security, 0)
        change = targets[security]["shares"] - held
        price = MARKS[signal][security]
        limit = price * 105 // 100 if change > 0 else (price * 95 + 99) // 100
        reserve = max(change, 0) * limit * 10003
        assert reserve <= account["cash_micro"]
        orders = [{"security_id": security, "held": held, "change": change, "limit_cents": limit,
                   "required_exit": False}] if change else []
        return {"status": "OK", "orders": orders, "reserve_micro": reserve}

    def session(self, request, fault):
        model, when, signal = (request[key] for key in ("model", "date", "signal"))
        security = SECURITY[model]
        self.session_calls.append((model, when))
        if fault == "mid_day" and model == "B" and when == SALE:
            return refusal("UNKNOWN", f"{self.path}/B/{when}/market/{security}", "Синтетическая цена отсутствует")
        fills = []
        price = MARKS[when][security]
        for order in request["orders"]:
            change = order["change"]
            fill = change if (price - order["limit_cents"]) * change <= 0 else 0
            fills.append({"security_id": security, "change": change, "filled": fill, "price_cents": price,
                          "fee_micro": abs(fill) * price * 3, "required_exit": False,
                          "release": RELEASE if fill < 0 else None})
        market = {"status": "OK", "prices_cents": {security: price}, "fills": fills}
        income = {"status": "OK", "earned": [], "paid": [], "rights": [], "earned_micro": 0, "paid_micro": 0}
        advance = self.advance({"op": "advance", "model": model, "date": when, "signal": signal, "days": list(SESSIONS),
                                "account": request["account"], "orders": request["orders"], "market": market, "income": income})
        if advance["status"] != "OK":
            return advance
        return {"status": "OK", "market": market, "income": income, "advance": advance}


def target_for(stage):
    model = stage["model"]
    row = stage["holdings"][0]
    qty = int(row["held_shares"])
    dollars = Fraction(row["mark_usd"])
    weight = {"H": Fraction(1, 5), "B": Fraction(1, 10), "M": Fraction(3, 25)}[model]
    if model == "H" and qty > 0 and dollars >= 125:
        weight = Fraction(4, 25)
    aim = int(weight * Fraction(stage["state"]["nav_usd"]) / dollars)
    return {row["security_id"]: {"shares": aim, "rule": "HOLD" if aim == qty and qty else "CELL"}}


def file_pin(path):
    return sha256(path.read_bytes()).hexdigest()


class FixtureSolver:
    def __init__(self, fault=None, log=None):
        self.fault, self.log = fault, log
        self.calls = []
        self.execute_calls = []
        self.roles = []

    def load(self, role):
        self.roles.append(role)
        return SimpleNamespace(process=self.process)

    def process(self, request, work):
        self.calls.append((request["op"], request["model"], request["date"]))
        if request["op"] == "stage":
            work.mkdir()
            (work / MOCK_INPUT).write_text(adapter.canonical(request), encoding="utf-8")
            (work / MOCK_COMMAND).write_text("Искусственный пример без исполнимого кода\n", encoding="utf-8")
            (work / "plan.json").write_text(adapter.canonical({"scope": SCOPE}), encoding="utf-8")
            files = {f: file_pin(work / f) for f in (MOCK_INPUT, MOCK_COMMAND)}
            return {"status": "OK", "argv": ["-I", MOCK_COMMAND], "cwd": ".", "files": files}
        stage = json.loads((work / MOCK_INPUT).read_text(encoding="utf-8"))
        assert request == {**stage, "op": "verify"}
        proof = json.loads((work / MOCK_EVIDENCE).read_text(encoding="utf-8"))
        assert proof["scope"] == SCOPE and proof["request_sha256"] == adapter.digest(stage)
        return {"status": "OK", "searches": len(proof["representations"]), "targets": proof["targets"],
                "evidence": {MOCK_EVIDENCE: file_pin(work / MOCK_EVIDENCE)}}

    def execute(self, ticket):
        self.execute_calls.append(deepcopy(ticket))
        if self.log is not None:
            assert self.log[-1]["kind"] == "decision_ticket" and self.log[-1]["ticket"] == ticket
        work = Path(ticket["cwd"])
        receipt = {"status": "OK", **{k: deepcopy(ticket[k]) for k in adapter.RECEIPT_FIELDS}}
        if self.fault == "wrong_path":
            receipt["path"] = "zero" if receipt["path"] == "nominal" else "nominal"
            return receipt
        if self.fault == "wrong_date":
            receipt["date"] = END
            return receipt
        if self.fault == "wrong_cwd":
            receipt["cwd"] = str(work.parent / "other")
            return receipt
        if self.fault == "refused" or (self.fault == "second_decision_stop"
                                       and ticket["date"] == SECOND and ticket["model"] == "B"):
            return refusal("STOP", "SYNTHETIC/receipt/budget", "Синтетический отказ исполнителя")
        stage = json.loads((work / MOCK_INPUT).read_text(encoding="utf-8"))
        if self.fault == "changed_task":
            (work / "plan.json").write_text("changed", encoding="utf-8")
            return receipt
        if self.fault == "missing_task":
            (work / MOCK_INPUT).unlink()
            return receipt
        modes = ticket["representations"][:3] if self.fault == "missing_proof" else ticket["representations"]
        witness = {"scope": SCOPE, "request_sha256": ticket["request_sha256"], "representations": modes,
                   "targets": target_for(stage)}
        (work / MOCK_EVIDENCE).write_text(adapter.canonical(witness), encoding="utf-8")
        return receipt


def simulate(root, path, walk, advance, *, fault=None):
    log = []
    data = FixtureData(path, advance)
    solver = FixtureSolver(fault, log)
    root.mkdir()

    def call(request):
        if request["op"] == "decision":
            work = root / f"{request['slot']}-{request['model']}-{request['date']}"
            return adapter.process(request, data, work, solver.execute, log.append)
        return data.session(request, fault)

    with patch.object(adapter, "bridge_module", lambda: solver):
        result = walk(path, schedule(path), call, log.append)
    return result, log, data, solver


def publication_copy(value, root):
    """Заменяет путь тестового каталога его именем в публикуемых журналах"""
    if isinstance(value, dict):
        return {k: (str(Path(v).relative_to(root)) if k == "cwd" and isinstance(v, str) and Path(v).is_absolute()
                    else publication_copy(v, root)) for k, v in value.items()}
    if isinstance(value, list):
        return [publication_copy(item, root) for item in value]
    return value
