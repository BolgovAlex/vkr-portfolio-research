"""Совместная проверка R83. Зависимость операции от цены или события на учебных данных"""
from collections import Counter
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PREV = HERE.parent
HQ = PREV.parent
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
        need(res["status"] == negative and res.get("issues"), op, negative, res)
        need(all(i.get("key") and i.get("reason") for i in res["issues"]), op, res)
        return res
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


def actions(today, info, events):
    freq = Counter(r["security_id"] for r in events)
    return call("rights", today, ids=info["ids"], events=events,
                coverage={i: freq[i] for i in info["ids"]})


def run(case, model, grid):
    year = case["year"]
    signals = case["signals"]
    initial, second = sorted(signals)[:2]
    need(case["label"] == "SYNTHETIC", year)
    stop_day = signals[second]["next_session"]
    account = dict(date=initial, model=model, cash_micro=100000000000, nav_micro=100000000000,
                   stock={}, marks_cents={}, rights=[], unsettled=[])
    decision = account
    for d, info in sorted(case["sessions"].items()):
        if d > stop_day:
            break
        s = info["signal"]
        month = signals[s]
        base = dict(synthetic=True, model=model, year=year, signal=s, date=s)
        orders, reserve = [], 0
        start = d == month["next_session"]
        if start:
            need(decision["date"] == s, d)
            entry = dict(base, account=decision, active=month["active"],
                         marks_cents=month["marks_cents"], next_session=d)
            prepared = call("prepare", entry)
            doc = dict(case["template"], signal=s, ids=month["active"])
            call("stage", base, **{k: prepared[k] for k in ("state", "holdings", "quotes")},
                 **forecast(model, doc))
            packet = call("packet", entry, targets=month["targets"])
            orders, reserve = packet["orders"], packet["reserve_micro"]
            need(reserve <= decision["cash_micro"], year, model, d)
        today = dict(base, account=account, date=d, calendar=grid)
        rights = actions(today, info, info["events"])
        codes = sorted(set(account["stock"]) | {r["security_id"] for r in orders})
        prices = {i: info["prices_cents"][i] for i in codes}
        close = call("close", today, orders=orders, prices_cents=prices)
        request = dict(today, actions=rights, orders=orders, reserve_micro=reserve)
        result = call("day", request, close=close)
        out = result["account"]
        need(out["date"] == d and out["nav_micro"] == account["nav_micro"] +
             rights["earned_micro"] - result["fees_micro"] and not result["failed_exits"],
             year, model, d, "base identity")
        if start and s == initial:
            # При одном и том же пропуске цены меняется только наличие заявки
            omitted = codes[0]
            partial = {k: v for k, v in prices.items() if k != omitted}
            rest = [r for r in orders if r["security_id"] != omitted]
            remaining = call("close", today, orders=rest, prices_cents=partial)
            reduced = call("day", today, close=remaining, actions=rights, orders=rest,
                             reserve_micro=sum(o["limit_cents"] * 10003 * o["change"] for o in rest))
            need(omitted not in reduced["account"]["stock"] and
                 not rights["earned"], year, model, d, "no exposure")
            blocked = call("close", today, "UNKNOWN", orders=orders, prices_cents=partial)
            yield (year, model, d, "no_order", omitted, "OK", d, "", "", reduced["account"]["nav_micro"])
            yield (year, model, d, "buy", omitted, "UNKNOWN", account["date"],
                   blocked["issues"][0]["key"], "", "")
        if d == second:
            need(rights["earned_micro"] == 4000000 and amount(out["rights"]) == 4000000,
                 year, d, "right outstanding")
            # Для сохранения позиции оценка по-прежнему обязательна
            omitted = min(account["stock"])
            partial = {k: v for k, v in prices.items() if k != omitted}
            blocked = call("close", today, "UNKNOWN", orders=[], prices_cents=partial)
            yield (year, model, d, "held", omitted, "UNKNOWN", account["date"],
                   blocked["issues"][0]["key"], "", "")
            # Перенос срока на закрытие меняет бюджет, доступный лишь утром
            event, = info["events"]
            alt = actions(today, info, [dict(event, scheduled=d)])
            changed = call("day", dict(request, actions=alt), close=close)
            full, restricted = changed["account"], changed["decision_account"]
            need(restricted["cash_micro"] == result["decision_account"]["cash_micro"] ==
                 full["cash_micro"] - 4000000 and
                 full["nav_micro"] == restricted["nav_micro"] == out["nav_micro"],
                 year, d, "posting")
            yield (year, model, d, "payment_on_signal", event["security_id"], "OK", d, "",
                   full["cash_micro"] - restricted["cash_micro"], full["nav_micro"])
        if d == stop_day:
            old, = [v for v in orders if v["required_exit"]]
            code = old["security_id"]
            need(code not in out["stock"] and amount(out["rights"]) == 125000 and
                 rights["paid_micro"] == 4000000, year, model, "right after sale")
            yield (year, model, d, "sold_with_right", code, "OK", d, "", amount(out["rights"]),
                   out["nav_micro"])
            partial = {k: v for k, v in prices.items() if k != code}
            blocked = call("close", today, "UNKNOWN", orders=orders, prices_cents=partial)
            yield (year, model, d, "exit_missing", code, "UNKNOWN", account["date"],
                   blocked["issues"][0]["key"], "", "")
            tick = old["limit_cents"] - 1
            refused = call("close", today, orders=orders, prices_cents={**prices, code: tick})
            kept = call("day", request, close=refused)
            need(kept["failed_exits"] == [code] and kept["account"]["stock"][code] == 1
                 and kept["account"]["rights"] == out["rights"], year, d, "exit")
            yield (year, model, d, "exit_below_limit", code, "OK", d, "NEXT_DECISION_BLOCKED",
                   amount(kept["account"]["rights"]), kept["account"]["nav_micro"])
        decision = result["decision_account"]
        account = out


processes = {}


def main(dest):
    sys.path.insert(0, str(HQ / "r66/results/astra"))
    root = HQ / "r82/shared"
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
    need(len(data) == 42, "controls")
    with dest.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow("year model date case security_id status last_confirmed issue "
                        "payment_or_unpaid_micro nav_micro".split())
        writer.writerows(data)
    print("MATCH 42 controlled observations, 12 synthetic stages, 0 solver runs")


if __name__ == "__main__":
    if sys.argv[1] == "--child":
        child(sys.argv[2])
    else:
        main(Path(sys.argv[1]))
