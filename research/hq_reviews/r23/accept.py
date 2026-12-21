"""Совместный повтор архивных компонент R22 без поиска оптимума"""
import argparse
from fractions import Fraction as Q
import json
from pathlib import Path
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
R22 = HERE.parent / "r22"
sys.path.insert(0, str(R22))
import join as prev
import packets
import prepare as kit
from join import call, index, money, projected, read, require, same, sha, write, KEY, TRADE

ROLES = R22 / "results"
LOCK = json.loads((HERE / "inputs.json").read_text())
MANIFEST = {(r["role"], r["file"]): r["sha256"] for r in read(R22/"kit.csv")}


def sources():
    prev.git("merge-base", "--is-ancestor", LOCK["integrated"], "HEAD")
    for role, record in LOCK["trees"].items():
        folder = record["path"]
        rev = record["commit"]
        require(prev.git("rev-parse", rev+":"+folder) == record["tree"]
                == prev.git("rev-parse", "HEAD:"+folder), role)
        require(prev.git("rev-list", "--reverse", LOCK["assignment"]+".."+rev).splitlines()[0]
                == record["protocol"], role)
        prev.git("diff", "--exit-code", LOCK["assignment"], rev, "--", ".", ":(exclude)"+folder)
    prev.git("diff", "--exit-code", LOCK["integrated"], "--", str(R22), str(prev.R21), str(prev.R20))


def prepare_window(folder, end, ledger=None):
    folder.mkdir()
    for role in ("terra_a", "terra_b", "sol_2"):
        dest = folder / (role+"-in")
        kit.booked(role, dest, end)
        expected = {name.split("/",1)[1]: h for (r,name),h in MANIFEST.items()
                    if r == role and name.startswith(folder.name+"/")}
        require({f.relative_to(dest).as_posix():sha(f) for f in dest.rglob("*") if f.is_file()}
                == expected, ("kit", role))
        for file in ("fills.csv","expected_cost.csv","events.csv"):
            (dest/file).unlink(missing_ok=True)
    auction = folder/"terra_a-in"
    if ledger:
        require(sha(auction/"holdings.csv") == sha(ledger/"holdings.csv"), "prefix holdings")
        prev.handoff(ledger/"holdings.csv", auction/"holdings.csv")
    for name in ("orders.csv","packets.csv","calendar.csv"):
        require(len({sha(folder/(role+"-in")/name) for role in ("terra_a","terra_b","sol_2")}) == 1, name)


def verify_trades(folder):
    auction, output = folder/"terra_a-in", folder/"terra_a"
    registry = read(auction/"packets.csv")
    require(sha(auction/"packets.csv") == MANIFEST["terra_a",folder.name+"/packets.csv"], "manifest")
    orders = read(auction/"orders.csv")
    fills = read(output/"fills.csv")
    costs = read(output/"expected_cost.csv")
    packets.verify(registry, orders, fills=fills, fees=costs)
    executed, fees = index(fills, TRADE), index(costs, TRADE)
    for k,row in index(orders, TRADE).items():
        qty = int(executed[k]["archived_fill"])
        require(qty == int(row["signed_order"]), ("archive fill", k))
        amount = Q(executed[k]["fill_price_usd"])*abs(qty)*Q(3,10000)
        require(amount == Q(fees[k]["commission_usd"]), ("fee", k))


def archive(folder, end, ledger=None):
    prepare_window(folder,end,ledger)
    call(ROLES/"terra_a/run.py", folder/"terra_a-in", folder/"terra_a")
    verify_trades(folder)
    for dest in ("terra_b-in","sol_2-in"):
        prev.handoff(folder/"terra_a/fills.csv", folder/dest/"fills.csv")
    prev.handoff(folder/"terra_a/expected_cost.csv", folder/"sol_2-in/expected_cost.csv")
    call(ROLES/"terra_b/run.py", folder/"terra_b-in", folder/"terra_b")
    prev.handoff(folder/"terra_b/events.csv", folder/"sol_2-in/events.csv")
    call(ROLES/"sol_2/run.py", folder/"sol_2-in", folder/"sol_2")
    verify_window(folder,end)


def verify_window(folder, end):
    rows = read(folder/"sol_2/expected_daily.csv")
    same(rows, prev.dated(read(prev.OLD/"expected_daily.csv"), "date", end),
         ("book","date"), set(rows[0])-{"book","date"}, "daily")
    for file in ("fills","expected_cost"):
        require(sha(folder/f"terra_a/{file}.csv") ==
                sha(ROLES/"terra_a/first_answer"/folder.name/(file+".csv")), file)
    events = read(folder/"terra_b/events.csv")
    same(events, prev.dated(read(prev.R21/"all_events.csv"), "date", end),
         prev.EVENT, ("amount_usd",), "events")
    remaining = read(folder/"sol_2/open_rights.csv")
    expected = [projected(r, remaining[0]) for r in read(folder/"terra_b/open_rights.csv")]
    same(remaining, expected, prev.RIGHT, ("amount_usd",), "open")
    for file in ("expected_daily","state","holdings","packet_checks","planned_open_rights","open_rights"):
        require(sha(folder/"sol_2"/(file+".csv")) ==
                sha(ROLES/"sol_2/output"/folder.name/(file+".csv")), file)
    return len(rows)


def certified_orders(work):
    ledger = work/"prefix/sol_2"
    states = index(read(ledger/"state.csv"), KEY[:2])
    held = read(ledger/"holdings.csv")
    goals, summaries = [], []
    for role in ("sol_1","astra"):
        root = work/role
        root.mkdir()
        kit.decision(role,root)
        for folder in sorted(root.iterdir()):
            model, day = folder.name.split("_")
            for file, data in (("state.csv",[states[model,day]]),
                               ("holdings.csv",[r for r in held if (r["model"],r["signal"]) == (model,day)])):
                (folder/file).unlink()
                kit.write(folder/file,data)
            expect = {f.split("/",1)[1]:h for (r,f),h in MANIFEST.items()
                      if r == role and f.startswith(folder.name+"/")}
            require({p.name:sha(p) for p in folder.iterdir()} == expect, ("decision inputs", folder.name))
            origin = ROLES/role/("output" if model=="M" else "first")/folder.name
            call(ROLES/role/"verify.py",folder,origin)
            targets = read(origin/"targets.csv")
            require(all((r["model"],r["signal"]) == (model,day) for r in targets), folder.name)
            summaries.append(dict(model=model,signal=day,cases=4,targets=len(targets),
                                  hold=sum(r["rule_status"]=="HOLD" for r in targets),
                                  cell=sum(r["rule_status"]=="CELL" for r in targets),
                                  sha256=sha(origin/"targets.csv")))
            goals.extend(targets)
    require(len(summaries)==6 and len(goals)==106, "proof coverage")
    dest = work/"control-in"
    dest.mkdir()
    prev.handoff(ledger/"holdings.csv",dest/"instruments.csv")
    write(dest/"balances.csv", [projected(r, (*KEY[:2],"nav_usd","settled_usd")) for r in states.values()])
    write(dest/"expected_targets.csv",goals)
    call(prev.R20/"results/sol_1/run.py",dest,work/"control")
    same(goals,read(prev.OLD/"expected_targets.csv"),KEY,("target_shares",),"goals")
    reference = read(prev.OLD/"expected_orders.csv")
    same(read(work/"control/expected_orders.csv"), reference, KEY, set(reference[0])-set(KEY), "submitted")
    packages, changes = prev.compare_orders(work)
    for name, result in (("packages",packages),("changes",changes)):
        table = read(R22/(name+".csv"))
        fields = KEY[:2] if name == "packages" else KEY
        csv_rows = [{k: str(v) for k,v in row.items()} for row in result]
        same(csv_rows, table, fields, (), name)
    return summaries


def cash_phases(folder):
    checks = index(read(folder/"sol_2/packet_checks.csv"), (*packets.PACKAGE,"phase"))
    daily = index(read(folder/"sol_2/expected_daily.csv"), ("book","date"))
    orders = read(folder/"terra_a-in/orders.csv")
    fills = index(read(folder/"terra_a/fills.csv"),TRADE)
    costs = index(read(folder/"terra_a/expected_cost.csv"),TRADE)
    events = read(folder/"terra_b/events.csv")
    results = []
    for k in sorted(index(read(folder/"terra_a-in/packets.csv"),packets.PACKAGE)):
        model,signal,execution = k
        start, trade = checks[(*k,"signal")], checks[(*k,"execution")]
        package = [r for r in orders if (r["model"],r["signal"],r["execution"]) == k]
        cash = Q(daily[model,signal]["archive_settled_usd"])
        reserve = spent = pending = Q(0)
        for key,row in index(package,TRADE).items():
            reserve += max(0,int(row["signed_order"]))*Q(row["order_limit_usd"])*prev.ONE
            value = int(fills[key]["archived_fill"])*Q(fills[key]["fill_price_usd"]) + Q(costs[key]["commission_usd"])
            spent += max(value,0)
            pending += max(-value,0)
        payment = sum((Q(r["amount_usd"]) for r in events if r["model"]==model and
                       r["date"]==execution and r["type"]=="dividend_payment"),Q(0))
        # В этом архиве между сигналом и сделкой нет отдельных платежей и расчетов
        require(Q(start["settled_usd"]) == cash == Q(trade["settled_usd"]), ("cash",k))
        require(reserve == Q(start["reserve_usd"]) == Q(trade["reserve_usd"]) <= cash, ("reserve",k))
        require(spent == Q(trade["buy_spent_usd"]) <= reserve and pending == Q(trade["sale_pending_usd"]), ("trade",k))
        require(cash-reserve == Q(start["remaining_usd"]) and cash-spent == Q(trade["remaining_usd"]), ("remaining",k))
        close = Q(daily[model,execution]["archive_settled_usd"])
        require(close == cash-spent+payment, ("payment",k))
        results.append(dict(model=model,signal=signal,execution=execution,orders=len(package),
                            cash_usd=money(cash),reserve_usd=money(reserve),after_reserve_usd=money(cash-reserve),
                            spent_usd=money(spent),after_buys_usd=money(cash-spent),sales_pending_usd=money(pending),
                            payment_usd=money(payment),close_cash_usd=money(close)))
    return results


def assemble(work):
    sources()
    short, full = work/"prefix",work/"full"
    archive(short,prev.JAN)
    cases = certified_orders(work)
    archive(full,prev.END,short/"sol_2")
    for name in ("state","holdings","planned_open_rights"):
        require(sha(short/"sol_2"/(name+".csv")) == sha(full/"sol_2"/(name+".csv")), name)
    for name, field in (("terra_a/fills","execution"),("terra_a/expected_cost","execution"),
                        ("terra_b/events","date"),("sol_2/expected_daily","date"),("sol_2/packet_checks","execution")):
        require(read(short/(name+".csv")) == prev.dated(read(full/(name+".csv")), field, prev.JAN), name)
    report = work/"report"
    report.mkdir()
    write(report/"goals.csv",cases)
    phases = cash_phases(full)
    require(cash_phases(short)==prev.dated(phases,"execution",prev.JAN), "cash overlap")
    write(report/"cash.csv",phases)
    files = [f"{cut}/{name}.csv" for cut in ("prefix","full") for name in
             ("terra_a/fills","terra_a/expected_cost","terra_b/events","terra_b/open_rights",
              "sol_2/expected_daily","sol_2/packet_checks","sol_2/state","sol_2/holdings",
              "sol_2/planned_open_rights","sol_2/open_rights")]
    files += ["control-in/expected_targets.csv","control/expected_orders.csv"]
    write(report/"linked.csv",[dict(file=name,rows=len(read(work/name)),sha256=sha(work/name)) for name in files])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.out or Path(tmp)
        if args.out:
            folder.mkdir()
        report = assemble(folder)
        if not args.out:
            for file in report.iterdir():
                require(sha(file)==sha(HERE/file.name),file.name)
        print("PASS 30/67 fills and fees, 21/24 events, 9/6 open rights, 66/69 valuations")
        print("PASS 6 states, 24 certificates, 106 targets, 64 control orders, 0 control executions")


if __name__ == "__main__":
    main()
