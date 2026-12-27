"""Совместная проверка R81. Только два искусственных примера и календарь"""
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
PREV = HQ / "r81"
ROLES = dict(prepare="sol_1", packet="sol_1", rights="sol_3", close="sol_4", day="sol_2")


def need(ok, *info):
    if not ok:
        raise ValueError(info)


def child():
    request = json.load(sys.stdin)
    need(request["synthetic"] is True, "artificial cases only")
    op = request["op"]
    role = ("sol_1" if request["model"] == "M" else "astra") if op == "stage" else ROLES[op]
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
    print(json.dumps(response, allow_nan=False))


def call(op, payload, negative=False, **kwargs):
    query = dict(payload, op=op, **kwargs)
    raw = subprocess.check_output([sys.executable, "-I", "-B", __file__, "--child"],
                                  input=json.dumps(query, allow_nan=False), text=True, timeout=30)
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


def run(number, case, model, grid):
    need(case["label"] == "SYNTHETIC", number)
    y, s, d = (case[k] for k in ("year", "signal", "date"))
    doc = case["document"]
    account = dict(case["account"], model=model)
    base = dict(synthetic=True, model=model, year=y, signal=s, date=s)
    entry = dict(base, account=account, active=doc["ids"], marks_cents=case["marks_cents"],
                 next_session=d)
    prepared = call("prepare", entry)
    call("stage", base, **{k: prepared[k] for k in ("state", "holdings", "quotes")},
         **forecast(model, doc))
    packet = call("packet", entry, targets=case["targets"])
    orders = packet["orders"]
    held = account["stock"]
    active, old = case["ids"][0], case["ids"][-1]
    expected = {active: 30} if number == 1 else {active: 9, old: -10}
    need(len(expected) == len(orders) and
         expected == {o["security_id"]: o["change"] for o in orders}, number, model, "shares")
    reserve = packet["reserve_micro"]
    need(reserve == (315094500 if number == 1 else 94528350), number, model, "cash reserve")
    today = dict(base, account=account, date=d, calendar=grid)
    events = case["events"]
    count = Counter(e["security_id"] for e in events)
    rights = call("rights", today, ids=case["ids"], events=events,
                  coverage={i: count[i] for i in case["ids"]})
    prices = {i: case["prices_cents"][i] for i in sorted(set(held) | set(expected))}
    close = call("close", today, orders=orders, prices_cents=prices)
    request = dict(today, actions=rights, orders=orders, reserve_micro=reserve)
    day = call("day", request, close=close)
    output = day["account"]
    stock = {active: 30 if number == 1 else 11}
    cash, pending, fee, earned, paid, nav = (
        (99699910000, 0, 90000, 0, 0, 99999910000) if number == 1 else
        (8721650, 95071470, 56880, 1250000, 3250000, 219293120))
    need((output["date"], output["cash_micro"], output["nav_micro"], output["stock"]) ==
         (d, cash, nav, stock), model, s, "account")
    need(output["marks_cents"] == {active: prices[active]} and not output["rights"], s, "assets")
    need((day["fees_micro"], rights["earned_micro"], rights["paid_micro"]) ==
         (fee, earned, paid), s, "flows")
    need(not day["failed_exits"] and day["released_micro"] == 0, s, "settlement")
    need(sum(r["amount_micro"] for r in output["unsettled"]) == pending, s, "pending")
    need(nav == cash + pending + stock[active]*prices[active]*10000, model, s, "nav")
    missing = call("close", today, True, orders=orders, prices_cents={})
    broken = dict(close, fills=close["fills"][1:])
    omitted = call("day", request, True, close=broken)
    refused = ""
    if number == 2:
        need(len(output["unsettled"]) == 1 and output["unsettled"][0]["release"] ==
             "2019-02-06", s, "T+2")
        need(sorted(r["amount_micro"] for r in rights["earned"]) == [0, earned], s, "zero")
        need(sorted(r["amount_micro"] for r in rights["paid"]) == [0, earned, 2000000], s)
        adverse = call("close", today, orders=orders, prices_cents={**prices, old: 949})
        alt = call("day", request, close=adverse)
        need(alt["failed_exits"] == [old] and alt["account"]["stock"][old] == 10, s, "exit")
        refused = old
    return (number, model, s, d, reserve, cash, pending, fee, earned, paid, nav, missing, omitted, refused)


def main(dest):
    sys.path.insert(0, str(HQ / "r66/results/astra"))
    cases = json.loads((PREV / "shared/artificial.json").read_bytes())
    with (HQ / "r80/panel/calendar.csv").open(newline="") as stream:
        dates = list(csv.DictReader(stream))
    need(len(cases) == 2, "cases")
    rows = [run(i, case, model, [v for v in dates if v["year"] == case["year"]])
            for i, case in enumerate(cases, 1) for model in ("H", "B", "M")]
    with dest.open("x", encoding="utf-8", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(("example model signal date reserve_micro cash_micro pending_micro fees_micro "
                      "earned_micro paid_micro nav_micro missing_price omitted_fill failed_exit_test").split())
        out.writerows(rows)
    print("MATCH 6 synthetic cases, 0 searches, 0 market accounts")


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        child()
    else:
        main(Path(sys.argv[1]))
