"""Совместная проверка R82. Только учебные операции и два календаря"""
from collections import Counter
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
PREV = HQ / "r82"
ROLES = dict(prepare="sol_1", packet="sol_1", rights="sol_3", close="sol_4", day="sol_2")


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def child(role):
    path = PREV / "results" / role / "adapter.py"
    sys.path.insert(0, str(path.parent))

    def guard(event, args):
        if event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "socket.connect"}:
            raise RuntimeError(event)
        if event == "import" and args[0].split(".")[-1] in {"search", "solve"}:
            raise RuntimeError(args[0])

    sys.addaudithook(guard)
    spec = importlib.util.spec_from_file_location("adapter", path)
    adapter = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = adapter
    spec.loader.exec_module(adapter)
    for line in sys.stdin:
        request = json.loads(line)
        need(request["synthetic"] is True, "artificial cases only")
        op = request["op"]
        if op == "stage":
            with tempfile.TemporaryDirectory() as work:
                folder = Path(work) / "task"
                response = adapter.process(request, folder)
                if response["status"] == "OK":
                    need(response["files"] and response["argv"], role, "empty task")
                    need(any(p.is_file() for p in folder.rglob("*")), role, "no files")
                    need(work not in json.dumps(response), role, "local paths")
        else:
            response = adapter.process(request)
        print(json.dumps(response, allow_nan=False), flush=True)


def worker(role):
    return [sys.executable, "-I", "-B", __file__, "--child", role]


def call(op, payload, negative=False, **kwargs):
    query = dict(payload, op=op, **kwargs)
    data = json.dumps(query, allow_nan=False) + "\n"
    if op == "stage":
        role = "sol_1" if query["model"] == "M" else "astra"
        raw = subprocess.check_output(worker(role), input=data, text=True, timeout=30)
    else:
        handle = processes[ROLES[op]]
        handle.stdin.write(data)
        handle.stdin.flush()
        raw = handle.stdout.readline()
    res = json.loads(raw)
    if negative:
        need(res["status"] in ("UNKNOWN", "STOP") and res.get("issues"), op, res.keys())
        return res["status"]
    need(res["status"] == "OK", op, res.get("issues"))
    return res


def forecast(model, doc):
    from kelly.scenarios import matrices
    policy = model if model != "M" else "H"
    name = "history" if policy == "H" else "boosted_market"
    data = dict(doc, forecasts={name: doc["forecasts"][name]})
    check = matrices((policy, data["signal"]), data)
    return dict(forecast=data, matrix_sha256={k: v["sha256"] for k, v in check.items()})


def amount(rows):
    return sum(v["amount_micro"] for v in rows)


def run(case, model, grid):
    y = case["year"]
    signals = case["signals"]
    initial = min(signals)
    need(case["label"] == "SYNTHETIC" and len(signals) == 12, y)
    need(sorted(case["sessions"]) == [r["date"] for r in grid if r["trading"] == "1"
                                      and r["date"] > initial], y, "calendar")
    account = dict(date=initial, model=model, cash_micro=100000000000, nav_micro=100000000000,
                   stock={}, marks_cents={}, rights=[], unsettled=[])
    count = Counter()
    for d, info in sorted(case["sessions"].items()):
        s = info["signal"]
        month = signals[s]
        base = dict(synthetic=True, model=model, year=y, signal=s, date=s)
        orders, reserve = [], 0
        start = d == month["next_session"]
        if start:
            need(account["date"] == s, y, d, "incoming account")
            entry = dict(base, account=account, active=month["active"],
                         marks_cents=month["marks_cents"], next_session=d)
            prepared = call("prepare", entry)
            doc = dict(case["template"], signal=s, ids=month["active"])
            call("stage", base, **{k: prepared[k] for k in ("state", "holdings", "quotes")},
                 **forecast(model, doc))
            targets = month["targets"]
            packet = call("packet", entry, targets=targets)
            orders, reserve = packet["orders"], packet["reserve_micro"]
            need(reserve <= account["cash_micro"], y, s, "reserve")
            count["stage"] += 1
        today = dict(base, account=account, date=d, calendar=grid)
        freq = Counter(e["security_id"] for e in info["events"])
        rights = call("rights", today, ids=info["ids"], events=info["events"],
                      coverage={i: freq[i] for i in info["ids"]})
        codes = sorted(set(account["stock"]) | {r["security_id"] for r in orders})
        prices = {i: info["prices_cents"][i] for i in codes}
        close = call("close", today, orders=orders, prices_cents=prices)
        request = dict(today, actions=rights, orders=orders, reserve_micro=reserve)
        result = call("day", request, close=close)
        out = result["account"]
        missing = omitted = ""
        if start and s == initial:
            need(freq == {"CUSIP.ZZ0000002": 1} and not account["stock"], y, d, "zero position")
            need(not (rights["earned"] or rights["paid"] or out["rights"]), d, "unearned")
            missing = call("close", today, True, orders=orders,
                           prices_cents={k: v for k, v in prices.items() if k != codes[0]})
            omitted = call("day", request, True, close=dict(close, fills=close["fills"][1:]))
        if start:
            wanted = {i: v["shares"] for i, v in targets.items() if v["shares"]}
            need(out["stock"] == wanted and not result["failed_exits"], model, d, "portfolio")
        else:
            need(out["stock"] == account["stock"], d, "no orders")
        bought = sum(max(o["change"], 0) for o in orders)
        sold = sum(max(-o["change"], 0) for o in orders)
        fees = result["fees_micro"]
        earned, paid = rights["earned_micro"], rights["paid_micro"]
        pending, unpaid = amount(out["unsettled"]), amount(out["rights"])
        cash, nav = out["cash_micro"], out["nav_micro"]
        shares = sum(out["stock"].values())
        zero = sum(r["amount_micro"] == 0 for r in rights["earned"])
        for e in info["events"]:
            if e["cash_usd"] == "0" and account["stock"].get(e["security_id"], 0):
                need(any(r["security_id"] == e["security_id"] and r["amount_micro"] == 0
                         for r in rights["earned"]), y, d, "zero entitlement")
        need(out["date"] == d and out["model"] == model and shares == 136, model, d)
        need(fees == 3000 * (bought + sold) and unpaid == amount(account["rights"]) + earned - paid,
             d, "fee or rights")
        need(nav == cash + pending + unpaid + shares * 10000000 ==
             account["nav_micro"] + earned - fees, model, d, "NAV")
        count.update(buy=bought, sell=sold, fee=fees, earned=earned, paid=paid, days=1, zero=zero)
        yield (y, model, s, d, int(start), bought, sold, reserve, cash, pending, unpaid, shares,
               fees, earned, paid, zero, nav, missing, omitted)
        account = out
    need(count["days"] == 252 and count["stage"] == 12 and count["zero"] > 0, y, model, count)
    need((count["buy"], count["sell"], count["fee"], count["earned"], count["paid"]) ==
         (312, 176, 1464000, 49375000, 45375000), y, model, count)
    need((cash, pending, unpaid, nav) == (98683911000, 0, 4000000, 100047911000), y, model)


processes = {}


def main(dest):
    sys.path.insert(0, str(HQ / "r66/results/astra"))
    root = PREV / "shared"
    with (root / "calendar.csv").open(newline="") as stream:
        dates = list(csv.DictReader(stream))
    data = []
    try:
        for role in sorted(set(ROLES.values())):
            processes[role] = subprocess.Popen(worker(role), stdin=subprocess.PIPE, text=True,
                                                stdout=subprocess.PIPE)
        for year in ("2019", "2021"):
            case = json.loads((root / f"synthetic_{year}.json").read_bytes())
            grid = [v for v in dates if v["year"] == year]
            for model in ("H", "B", "M"):
                data.extend(run(case, model, grid))
    finally:
        for handle in processes.values():
            handle.stdin.close()
            handle.wait(timeout=10)
    need(all(p.returncode == 0 for p in processes.values()), "workers")
    with dest.open("x", encoding="utf-8", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(("year model signal date stage buy sell reserve_micro cash_micro pending_micro "
                      "rights_micro shares fees_micro earned_micro paid_micro zero_earned nav_micro "
                      "missing_price omitted_fill").split())
        out.writerows(data)
    print("MATCH 6 synthetic paths, 1512 transitions, 72 synthetic stages, 0 solver runs")


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        child(sys.argv[2])
    else:
        main(Path(sys.argv[1]))
