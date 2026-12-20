"""Интеграция двух независимых цепочек R20 в чистых папках"""
import argparse
import csv
from datetime import date
from collections import Counter
from fractions import Fraction as F
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R20 = HERE.parent / "r20"
sys.path.insert(0, str(HERE))
from postings import ledger, reconstruct

META = json.loads((HERE / "inputs.json").read_bytes())
OUTPUT = dict(astra="expected_targets.csv", sol_1="expected_orders.csv",
              terra_a="expected_cost.csv", terra_b="expected_events.csv", sol_2="expected_daily.csv")
KEY = ("model", "signal", "security_id")


def need(ok, what):
    if not ok:
        raise ValueError(what)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def verify_sources():
    base = META["assignment"]
    git("merge-base", "--is-ancestor", META["integrated"], "HEAD")
    for item in META["trees"].values():
        rev, folder = item["commit"], item["path"]
        git("merge-base", "--is-ancestor", rev, META["integrated"])
        need(git("rev-parse", rev+":"+folder) == git("rev-parse", "HEAD:"+folder)
             == item["tree"], folder)
        need(git("rev-list", "--reverse", base+".."+rev).splitlines()[0] == item["protocol"], rev)
        git("diff", "--exit-code", "HEAD", "--", folder)
    for name, sha in META["sha256"].items():
        need(digest(ROOT/name) == sha, name)


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def index(path, fields):
    data = {}
    for row in rows(path):
        k = tuple(row[f] for f in fields)
        need(k not in data, ("duplicate",k))
        data[k] = row
    return data


def write_csv(path, data):
    with path.open("x", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def cli(module, *args):
    result = subprocess.run([sys.executable, "-I", "-B", str(module), *map(str,args)],
                            cwd=ROOT, capture_output=True, text=True)
    need(result.returncode == 0, (module.name, result.stderr, result.stdout))


def produce(name, source, dest):
    cli(R20/"results"/name/"run.py", source, dest)
    return dest / OUTPUT[name]


def consumer(directory, primary, incoming):
    # Эталоны потребителей не копируем. Связанные входы берем из текущего запуска
    hashes = {r["path"]:r["sha256"] for r in rows(R20/"prefix_files.csv")}
    directory.mkdir()
    for name in primary:
        src = R20/"prefix"/name
        need(digest(src) == hashes[name] and not name.startswith("expected_"), name)
        (directory/name).write_bytes(src.read_bytes())
    for name, src in incoming.items():
        dest = directory/OUTPUT[name]
        need(not dest.exists(), dest.name)
        dest.write_bytes(src.read_bytes())
        need(digest(dest) == digest(src), name)


def wire(work):
    out = {}
    for name in ("astra", "terra_a", "terra_b"):
        directory = work/(name+"-in")
        cli(R20/"role.py", "prepare", name, directory)
        out[name] = produce(name, directory, work/name)
    consumer(work/"sol_1-in", ("instruments.csv", "balances.csv"), {"astra": out["astra"]})
    consumer(work/"sol_2-in", ("calendar.csv", "archive_fills.csv", "marks.csv"),
             {name: out[name] for name in ("terra_a", "terra_b")})
    out["sol_1"] = produce("sol_1", work/"sol_1-in", work/"sol_1")
    out["sol_2"] = post_ledger(work/"terra_b-in", work/"sol_2-in", work/"sol_2")
    return out


def event_evidence(terra, directory):
    dates = ledger.read_calendar(directory)
    need(ledger.read_calendar(terra) == dates, "calendars")
    prev = dict(zip(dates[1:], dates))
    key = ("model","date","security_id")
    rights = index(terra/"rights.csv", key)
    overnight = index(terra/"overnight.csv", key)
    actual = index(directory/ledger.EVENTS, ledger.EVENT_KEY)
    expected, evidence = {}, {}
    for k, row in rights.items():
        book, ex, sid = k
        paid = row["scheduled_date"]
        need(ex in prev and k in overnight and overnight[k]["previous_close"] == prev[ex], k)
        held, rate = int(overnight[k]["held"]), F(row["per_share_usd"])
        need(held >= 0 and rate >= 0 and date.fromisoformat(paid).isoformat() == paid and paid >= ex, k)
        evidence[k] = held, rate
        expected[book,ex,sid,ledger.ENTITLEMENT,ex] = held*rate
        if paid <= dates[-1]:
            expected[book,paid,sid,ledger.PAYMENT,ex] = held*rate
    need(actual.keys() == expected.keys(), "event coverage")
    for k, amount in expected.items():
        need(F(actual[k]["amount_usd"]) == amount, k)
    return evidence


def post_ledger(terra, directory, dest):
    evidence = event_evidence(terra,directory)
    data = reconstruct(directory,evidence)
    dest.mkdir()
    ledger.write_output(dest,data)
    return dest/ledger.OUTPUT


def verify_balances(work, output):
    daily = index(output["sol_2"], ("book","date"))
    balances = index(work/"sol_1-in"/"balances.csv", ("model","signal"))
    for k,row in balances.items():
        need(F(daily[k]["archive_nav_usd"]) == F(row["nav_usd"]) and
             F(daily[k]["archive_settled_usd"]) == F(row["settled_usd"]), k)
    fills = index(work/"sol_2-in"/ledger.FILLS, ledger.TRADE_KEY)
    orders = index(work/"terra_a-in"/"archive_orders.csv", ledger.TRADE_KEY)
    costs = index(output["terra_a"], ledger.TRADE_KEY)
    need(len(orders) == 67 and orders.keys() == fills.keys() == costs.keys(), "trade coverage")
    held = Counter()
    for (model,signal,day,sid),row in sorted(fills.items()):
        k = model,signal,day,sid
        before = held[model,sid]
        qty = int(row["archived_fill"])
        need(before == int(orders[k]["held_at_signal"]) and qty == int(orders[k]["signed_order"]), k)
        fee = F(costs[k]["commission_usd"])
        need(fee == abs(qty)*F(row["fill_price_usd"])*F(3,10000), k)
        held[model,sid] += qty
    for (model,signal,sid),row in index(work/"sol_1-in"/"instruments.csv",KEY).items():
        prior = sum(int(t["archived_fill"]) for (b,_,d,i),t in fills.items()
                    if b==model and i==sid and d <= signal)
        need(prior == int(row["held_shares"]), (model,signal,sid))


def summarize(output):
    targets, orders = (index(output[r],KEY) for r in ("astra","sol_1"))
    need(targets.keys()==orders.keys() and len(orders)==106, "targets")
    fees = rows(output["terra_a"])
    end = index(output["sol_2"],("book","date"))
    events = rows(output["terra_b"])
    report = []
    for book in ledger.BOOKS:
        t = [r for (b,_,_),r in targets.items() if b == book]
        o = [r for (b,_,_),r in orders.items() if b == book]
        f = [r for r in fees if r["model"] == book]
        e = [r for r in events if r["model"] == book]
        account = end[book,ledger.END]
        fee = sum(F(r["commission_usd"]) for r in f)
        report.append(dict(model=book,targets=len(t),hold=sum(r["rule_status"]=="HOLD" for r in t),
                       control_orders=sum(int(r["published_control_sent_signed"])!=0 for r in o),
                       archive_fills=len(f),archive_fees_usd=ledger.amount_text(fee),
                       claims=sum(r["type"]==ledger.ENTITLEMENT for r in e),
                       payments=sum(r["type"]==ledger.PAYMENT for r in e),
                       closes=sum(b==book for b,_ in end),
                       **{k:v for k,v in account.items() if k.startswith("archive_")}))
    need(sum(r["control_orders"] for r in report)==64 and len(end)==69, "totals")
    return report


def assemble(work):
    output = wire(work)
    # Сначала выпущены все пять файлов, теперь сопоставляем с эталонами
    for name, path in output.items():
        cli(R20/"role.py","check",name,path.parent)
    verify_balances(work,output)
    directory = work/"sol_2-in"
    # Независимый нулевой контроль исходного Sol 2 только на архивных событиях
    native = produce("sol_2", directory, work/"sol_2-original")
    need(digest(native) == digest(output["sol_2"]), "posting compatibility")
    links = []
    for producer,consumer_name in (("astra","sol_1"),("terra_a","sol_2"),("terra_b","sol_2")):
        path = output[producer]
        received = work/(consumer_name+"-in")/path.name
        need(digest(path)==digest(received), producer)
        links.append(dict(producer=producer,consumer=consumer_name,file=path.name,
                          rows=len(rows(path)),sha256=digest(path)))
    write_csv(work/"links.csv",links)
    write_csv(work/"summary.csv",summarize(output))
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,help="новая папка для входов, выходов и сверок")
    parser.add_argument("--ledger", nargs=2, type=Path, metavar=("TERRA_B_IN", "SOL_2_IN"),
                        help="проверить события и пересчитать только расширенный счет")
    args = parser.parse_args()
    if args.ledger:
        if not args.out:
            parser.error("--ledger требует --out")
        try:
            file = post_ledger(*args.ledger,args.out)
        except (ledger.Rejected, KeyError, OSError, ValueError, ZeroDivisionError, csv.Error) as exc:
            detail = getattr(exc,"detail",{"status":"STOP","reason":str(exc)})
            parser.exit(1,json.dumps(detail,ensure_ascii=False)+"\n")
        print("PASS",file.name,len(rows(file)),digest(file))
        return
    verify_sources()
    with tempfile.TemporaryDirectory() as tmp:
        work = args.out or (Path(tmp)/"check")
        work.mkdir()
        output = assemble(work)
        if args.out is None:
            for name in ("links.csv","summary.csv"):
                need(digest(work/name)==digest(HERE/name), name)
        for role,path in output.items():
            print(role,len(rows(path)),digest(path))
        print("PASS 3 handoffs, 106 targets, 64 control orders, 67 archived fills, 69 closes")


if __name__ == "__main__":
    main()
