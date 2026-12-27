from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import adapter


SCOPE = "SYNTHETIC_ONLY"
START = "2036-01-01"
SECURITY = {"H": "SYN.A", "B": "SYN.B", "M": "SYN.A"}
TASK = "synthetic_request.json"
EVIDENCE = "synthetic_witness.json"


def trading_days():
    current = date.fromisoformat(START)
    days = []
    while len(days) < 252:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days.append(current.isoformat())
    return tuple(days)


DAYS = trading_days()
SIGNALS = (START, *DAYS[20:-1:21])
END, SECOND, EX, SALE, PAYMENT, T2, RELEASE = DAYS[-1], SIGNALS[1], DAYS[19], DAYS[21], DAYS[22], DAYS[23], DAYS[24]
PRICES = {d: {"SYN.A": 10_000 + i, "SYN.B": 12_000 + 2 * i} for i, d in enumerate((START, *DAYS))}


def slots(path):
    offset = 0 if path == "nominal" else 36
    return [{"path": path, "slot": offset + 3*i+j+1, "model": model, "signal": signal,
             "days": list(DAYS[21*i:21*(i+1)]), "authorization": SCOPE}
            for i, signal in enumerate(SIGNALS) for j, model in enumerate(adapter.MODELS)]


def usd(amount, unit):
    return str(Fraction(amount, unit))


def target_for(model, signal):
    window = SIGNALS.index(signal)
    if model == "H":
        return (40, 0)[window] if window < 2 else 20 + window % 3
    if model == "B":
        return 25 - window % 3
    return (10, 13)[window] if window < 2 else 12 + window % 3


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def pin(path):
    return sha256(path.read_bytes()).hexdigest()


class FixtureRefusal(ValueError):
    def __init__(self, answer):
        self.answer = answer


class FixtureData:
    def __init__(self, path, advance, fault=None):
        self.path, self.advance, self.fault = path, advance, fault
        self.input_calls = []
        self.packet_calls = []
        self.session_calls = []

    def inputs(self, account):
        self.input_calls.append((account["model"], account["date"]))
        model, signal = account["model"], account["date"]
        security = SECURITY[model]
        if self.fault == "decision_stop" and model == "B" and signal == SECOND:
            raise FixtureRefusal(adapter.refusal(f"{self.path}/B/{signal}/synthetic_inputs",
                                                 "Синтетический отказ на входе решения"))
        row = {"signal": signal, "security_id": security, "mark_usd": usd(PRICES[signal][security], 100)}
        return {
            "op": "stage", "model": model, "date": signal, "forecast": {"scope": SCOPE},
            "matrix_sha256": {"separate": "synthetic", "once": "synthetic"},
            "state": {
                "model": model, "signal": signal, "nav_usd": usd(account["nav_micro"], 1_000_000),
                "settled_usd": usd(account["cash_micro"], 1_000_000),
                "unsettled_usd": usd(sum(r["amount_micro"] for r in account["unsettled"]), 1_000_000),
                "rights_usd": usd(sum(r["amount_micro"] for r in account["rights"]), 1_000_000),
            },
            "holdings": [{**row, "model": model, "held_shares": str(account["stock"].get(security, 0))}],
            "quotes": [{**row, "active": "1"}],
        }

    def portfolio(self, account, targets):
        model, signal = account["model"], account["date"]
        self.packet_calls.append((model, signal))
        security = SECURITY[model]
        held = account["stock"].get(security, 0)
        change = targets[security]["shares"] - held
        price = PRICES[signal][security]
        limit = price * 105 // 100 if change > 0 else (price * 95 + 99) // 100
        reserve = max(change, 0) * limit * 10003
        assert reserve <= account["cash_micro"]
        orders = [{"security_id": security, "held": held, "change": change, "limit_cents": limit,
                   "required_exit": False}] if change else []
        return {"status": "OK", "orders": orders, "reserve_micro": reserve}

    def session(self, signal, when, account, orders):
        model, security = account["model"], SECURITY[account["model"]]
        self.session_calls.append((model, when))
        if self.fault == "mid_day" and model == "B" and when == SALE:
            return adapter.refusal(f"{self.path}/B/{when}/market/{security}", "Синтетическая цена отсутствует", "UNKNOWN")
        price = PRICES[when][security] + (1 if self.fault == "one_row" and when == END and model == "B" else 0)
        prices = {security: price} if account["stock"] or orders else {}
        fills = []
        for order in orders:
            change = order["change"]
            fill = change if (price - order["limit_cents"]) * change <= 0 else 0
            release = DAYS[DAYS.index(when) + 3] if fill < 0 else None
            fills.append({"security_id": security, "change": change, "filled": fill, "price_cents": price,
                          "fee_micro": abs(fill) * price * 3, "required_exit": False, "release": release})
        market = {"status": "OK", "prices_cents": prices, "fills": fills}
        earned = []
        if (when, security) == (EX, "SYN.A"):
            earned = [{"security_id": security, "origin": when, "planned": PAYMENT,
                       "amount_micro": account["stock"].get(security, 0) * 500_000}]
        if (when, model) == (END, "B"):
            future = (date.fromisoformat(END) + timedelta(days=14)).isoformat()
            earned = [{"security_id": security, "origin": when, "planned": future,
                       "amount_micro": account["stock"].get(security, 0) * 250_000}]
        before_pay = account["rights"] + earned
        paid = [r for r in before_pay if r["planned"] <= when]
        remaining = [r for r in before_pay if r["planned"] > when]
        income = {"status": "OK", "earned": earned, "paid": paid, "rights": remaining,
                  "earned_micro": sum(r["amount_micro"] for r in earned),
                  "paid_micro": sum(r["amount_micro"] for r in paid)}
        advanced = self.advance({"op": "advance", "model": model, "date": when, "signal": signal,
                                 "days": [START, *DAYS], "account": account, "orders": orders,
                                 "market": market, "income": income})
        if advanced["status"] != "OK":
            return advanced
        return {"status": "OK", "market": market, "income": income, "advance": advanced}


class FixtureSolver:
    def __init__(self, decision):
        self.decision = decision
        self.calls = []
        self.tickets = []

    def load(self, role):
        assert role in ("astra", "sol_1")
        return self

    def process(self, req, work):
        assert req["forecast"]["scope"] == SCOPE
        self.calls.append((req["op"], req["model"], req["date"]))
        if req["op"] == "stage":
            work.mkdir()
            (work / TASK).write_text(self.decision.canonical(req), encoding="utf-8")
            return {"status": "OK", "argv": ["-I", TASK], "cwd": ".", "files": {TASK: pin(work / TASK)}}
        stage = read_json(work / TASK)
        assert req == {**stage, "op": "verify"}
        proof = read_json(work / EVIDENCE)
        assert proof["scope"] == SCOPE and proof["stage_sha256"] == self.decision.digest(stage)
        return {"status": "OK", "searches": len(proof["modes"]), "targets": proof["targets"],
                "evidence": {EVIDENCE: pin(work / EVIDENCE)}}

    def execute(self, ticket):
        self.tickets.append(deepcopy(ticket))
        work = Path(ticket["cwd"])
        stage = read_json(work / TASK)
        model, signal = stage["model"], stage["date"]
        row = stage["holdings"][0]
        held, goal = int(row["held_shares"]), target_for(model, signal)
        targets = {row["security_id"]: {"shares": goal, "rule": "HOLD" if goal == held and held else "CELL"}}
        proof = {"scope": SCOPE, "stage_sha256": self.decision.digest(stage),
                 "modes": ticket["representations"], "targets": targets}
        (work / EVIDENCE).write_text(self.decision.canonical(proof), encoding="utf-8")
        return {"status": "OK", **{k: ticket[k] for k in self.decision.RECEIPT_FIELDS}}


def simulate(out, path, fault=None):
    used = adapter.components()
    bridge = adapter.load_component("fixture_advance", adapter.HQ / "r58/results/sol_2/adapter.py")
    data = FixtureData(path, bridge.process, fault)
    solver = FixtureSolver(used.decision)
    with patch.object(used.decision, "bridge_module", lambda: solver):
        result = adapter.run_path(path, slots(path), data, solver.execute, out)
    return result, data, solver


def read_log(out):
    return list(adapter.components().journal.read_journal(out / "journal.jsonl"))


def normalized(value, root):
    if isinstance(value, dict):
        return {k: (str(Path(v).relative_to(root)) if k == "cwd" and isinstance(v, str) and Path(v).is_absolute()
                    else normalized(v, root)) for k, v in value.items()}
    if isinstance(value, list):
        return [normalized(item, root) for item in value]
    return value


def full_control(out, path):
    used = adapter.components()
    result, data, solver = simulate(out, path)
    assert result["status"] == "OK" and result["last_common"] == END, result
    assert len(data.session_calls) == 756 and len(solver.tickets) == 36
    assert data.input_calls == data.packet_calls and len(data.input_calls) == 36
    records = read_log(out)
    by_kind = {name: [r for r in records if r["kind"] == name]
               for name in ("decision_ticket", "decision_receipt", "decision", "session")}
    decisions, states = {}, {m: used.walk.empty_account(m, START) for m in adapter.MODELS}
    for row in records:
        model, stamp, kind = (row[k] for k in ("model", "date", "kind"))
        if kind == "decision_ticket":
            assert row["request"]["account"] == states[model]
        elif kind == "decision":
            decisions.setdefault(stamp, []).append(model)
        elif kind == "session":
            assert decisions[row["request"]["signal"]] == list(adapter.MODELS)
            assert row["request"]["account"] == states[model]
            states[model] = row["response"]["advance"]["account"]
    assert states == result["accounts"]

    canonical = [f"{m}/{name}.csv" for m in adapter.MODELS for name in used.journal.HEADERS]
    canonical.extend(f"{name}.json" for name in used.journal.CHECKS)
    hashes = {name: pin(out / name) for name in canonical}
    status = read_json(out / "status.json")
    assert status["canonical_status"] == "OK" and all(status["files_sha256"][k] == h for k, h in hashes.items())
    custody = {}
    for name, kind in (("tickets", "decision_ticket"), ("receipts", "decision_receipt")):
        source = list(used.journal.read_journal(out / (name + ".jsonl")))
        assert source == by_kind[kind] and len(source) == 36
        compact = normalized(source, out)
        custody[name] = {"rows": len(source), "normalized_sha256": sha256(
            ("\n".join(used.journal.canonical(r) for r in compact) + "\n").encode()).hexdigest()}
    ticket, receipt = by_kind["decision_ticket"][0]["ticket"], by_kind["decision_receipt"][0]["receipt"]
    identity = used.decision.RECEIPT_FIELDS
    assert all(ticket[k] == receipt[k] for k in identity)
    sample = normalized({"ticket": ticket, "receipt": receipt}, out)
    summary = {"path": path, "scope": SCOPE, "first_signal": START, "last_common": END, "windows": len(SIGNALS),
               "sessions_per_book": len(DAYS), "journal_decisions": len(by_kind["decision"]),
               "journal_sessions": len(by_kind["session"]), "canonical_hashes": hashes,
               "custody": custody, "first_ticket_and_receipt": sample}
    return summary, by_kind["session"]


def account_at(rows, when):
    return {r["model"]: r["response"]["advance"]["account"] for r in rows if r["date"] == when}


def stops_control(out, path, baseline, fault):
    result, data, solver = simulate(out, path, fault)
    expected = "UNKNOWN" if fault == "mid_day" else "STOP"
    assert result["status"] == expected and result["last_common"] == SECOND, result
    assert result["accounts"] == account_at(baseline, SECOND)
    used = adapter.components().journal
    for model in adapter.MODELS:
        prefix = used.table_rows(out / model / "daily.csv", used.HEADERS["daily"])
        assert len(prefix) == 22 and prefix[-1]["date"] == SECOND
        expected_prefix = [used.account_row(adapter.components().walk.empty_account(model, START))]
        expected_prefix.extend(used.account_row(row["response"]["advance"]["account"]) for row in baseline
                               if row["model"] == model and row["date"] <= SECOND)
        assert prefix == expected_prefix
    if fault == "mid_day":
        assert result["partial_accounts"] == {"H": account_at(baseline, SALE)["H"]}
        assert data.session_calls[-2:] == [("H", SALE), ("B", SALE)]
    else:
        assert not result["partial_accounts"] and all(d <= SECOND for _, d in data.session_calls)
        assert data.input_calls[-1] == ("B", SECOND)
        assert (solver.tickets[-1]["model"], solver.tickets[-1]["date"]) == ("H", SECOND)
    log = read_log(out)
    stop = log[-1]
    assert stop["kind"] == "stop" and stop["issues"] == result["issues"]
    summary = {"path": path, "status": result["status"], "issues": result["issues"], "last_common": SECOND,
               "common_matches_full": True, "partial_accounts": result["partial_accounts"],
               "known_daily_records_per_book_with_start": 22,
               "failed_call": {k: stop[k] for k in ("model", "date", "slot")}}
    if fault == "decision_stop":
        assert log[-2]["kind"] == "decision_stop" and log[-2]["phase"] == "inputs"
        summary["decision_phase"] = log[-2]["phase"]
    return summary


def cash_control(rows):
    stages = {name: account_at(rows, when)["H"] for name, when in
              (("earned", EX), ("sold", SALE), ("paid", PAYMENT), ("settled_t2", T2), ("released", RELEASE))}
    assert stages["earned"]["rights"][0]["amount_micro"] == 20_000_000
    assert not stages["sold"]["stock"] and stages["sold"]["rights"] == stages["earned"]["rights"]
    assert stages["sold"]["unsettled"][0]["release"] == RELEASE
    assert stages["paid"]["cash_micro"] - stages["sold"]["cash_micro"] == 20_000_000
    assert stages["paid"]["cash_micro"] == stages["settled_t2"]["cash_micro"]
    net = stages["sold"]["unsettled"][0]["amount_micro"]
    assert net == 4_007_597_360 and stages["released"]["cash_micro"] - stages["settled_t2"]["cash_micro"] == net
    comparison = account_at(rows, END)["B"]["rights"]
    assert comparison and comparison[0]["planned"] > END
    return {"scope": SCOPE, "model": "H", "stages": {
        name: {"date": r["date"], "cash_micro": r["cash_micro"], "nav_micro": r["nav_micro"],
               "pending_micro": sum(a["amount_micro"] for a in r["unsettled"]),
               "rights_micro": sum(a["amount_micro"] for a in r["rights"])}
        for name, r in stages.items()}, "B_right_after_horizon": comparison}


def record_synthetic(work):
    full, rows = {}, {}
    for path in adapter.PATHS:
        full[path], rows[path] = full_control(work / path, path)
    equal = adapter.compare_paths(work / "nominal", work / "zero")
    assert equal["status"] == "OK" and equal["equal"] and equal["files_compared"] == 12, equal
    assert full["nominal"]["canonical_hashes"] == full["zero"]["canonical_hashes"]
    assert full["nominal"]["first_ticket_and_receipt"]["ticket"]["task_id"] != full["zero"]["first_ticket_and_receipt"]["ticket"]["task_id"]

    changed = work / "one_row"
    result, _, _ = simulate(changed, "zero", "one_row")
    assert result["status"] == "OK", result
    difference = adapter.compare_paths(work / "nominal", changed)
    assert difference["status"] == "OK" and not difference["equal"], difference
    varying = [key for key, answer in difference["files"].items() if not answer["same_bytes"]]
    assert varying == ["B/daily.csv"] and all(value["equal"] for value in difference["checks"].values()), difference
    boundary = difference["first_difference"]
    assert (boundary["date"], boundary["row"]) == (END, 253), difference
    ns = adapter.components().journal
    left = ns.table_rows(work / "nominal/B/daily.csv", ns.HEADERS["daily"])
    right = ns.table_rows(changed / "B/daily.csv", ns.HEADERS["daily"])
    assert len(left) == len(right) == 253 and left[:-1] == right[:-1] and left[-1] != right[-1]

    stops = {fault: [stops_control(work / f"{fault}_{path}", path, rows[path], fault) for path in adapter.PATHS]
             for fault in ("mid_day", "decision_stop")}
    for answers in stops.values():
        assert answers[0]["last_common"] == answers[1]["last_common"]
        assert answers[0]["partial_accounts"] == answers[1]["partial_accounts"]
    return {"equal_passes": full, "comparison": equal, "one_row": difference,
            "stops": stops, "cash_example": cash_control(rows["nominal"])}
