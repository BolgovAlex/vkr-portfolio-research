"""Совместная проверка R21. Подачи для модели Close только из описи R20"""
import argparse
import csv
from fractions import Fraction as Q
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
R21, R20 = HERE.parent / "r21", HERE.parent / "r20"
OLD, MARKET = R20 / "prefix", R21 / "market"
DAYS = ("2019-12-31", "2020-01-31")
JAN, END = DAYS[1], "2020-02-03"
KEY = ("model", "signal", "security_id")
TRADE = ("model", "signal", "execution", "security_id")
EVENT = ("model", "date", "security_id", "type", "origin")
RIGHT = ("model", "security_id", "origin")
ONE = Q(10003, 10000)


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def verify_sources():
    spec = json.loads((HERE / "inputs.json").read_text())
    git("merge-base", "--is-ancestor", spec["integrated"], "HEAD")
    for item in spec["trees"].values():
        folder = item["path"]
        git("merge-base", "--is-ancestor", spec["assignment"], item["commit"])
        git("merge-base", "--is-ancestor", item["commit"], spec["integrated"])
        require(git("rev-parse", item["commit"]+":"+folder) == item["tree"]
                == git("rev-parse", "HEAD:"+folder), folder)
    git("diff", "--exit-code", spec["integrated"], "--", str(R21 / "results"),
        str(R21 / "market"), str(R21 / "all_events.csv"), str(R21 / "postings.py"),
        str(R20 / "prefix"), str(R20 / "results"))


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames), path)
        data = list(reader)
    require(all(None not in row and None not in row.values() for row in data), path)
    return data


def write(path, data):
    require(data, path)
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(data[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(data)


def index(data, fields):
    result = {}
    for r in data:
        k = tuple(r[name] for name in fields)
        require(all(k) and k not in result, ("key", k))
        result[k] = r
    return result


def same(left, right, fields, numeric, label):
    a, b = index(left, fields), index(right, fields)
    require(a and a.keys() == b.keys(), (label, "keys", sorted(a.keys() ^ b.keys())[:2]))
    for k, row in a.items():
        require(row.keys() == b[k].keys(), (label, "fields", k))
        for name, value in row.items():
            ref = b[k][name]
            if name in numeric and value and ref:
                value, ref = Q(value), Q(ref)
            require(value == ref, (label, k, name, value, ref))


def call(script, *args):
    proc = subprocess.run([sys.executable, "-I", "-S", "-B", str(script), *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True)
    require(proc.returncode == 0, (script.parent.name, script.name, proc.stderr[-850:], proc.stdout[-550:]))


def program(role, script="run", wave=R21):
    return wave / "results" / role / (script + ".py")


def handoff(source, dest):
    shutil.copyfile(source, dest)
    require(sha(source) == sha(dest), dest)


def dated(data, field, end):
    return [r for r in data if r[field] <= end]


def projected(row, fields):
    return {f: row[f] for f in fields}


def prepare_window(folder, end):
    # Заранее задаем календарь и состав архивных заявок, отдельно от контрольных целей
    folder.mkdir()
    dates = dated(read(OLD / "calendar.csv"), "date", end)
    orders = dated(read(OLD / "archive_orders.csv"), "execution", end)
    index(orders, TRADE)
    names = ("auction", "fee", "rights", "ledger")
    auction, fee, rights, ledger = [folder / (name+"-in") for name in names]
    for path in (auction, rights, ledger):
        path.mkdir()
        write(path / "calendar.csv", dates)
    fee.mkdir()
    write(auction / "archive_orders.csv", orders)
    handoff(auction / "archive_orders.csv", fee / "archive_orders.csv")
    marks, closes, plans = [], [], []
    for day in DAYS:
        src = MARKET / day
        signal = read(src / "marks.csv")
        marks.extend(signal)
        if day >= end:
            continue
        prices = read(src / "closes.csv")
        events = read(src / "events.csv")
        require(all(day < r["date"] <= end for r in prices + events), (day, end))
        closes.extend(prices)
        plans.extend(dict(origin=r["date"], security_id=r["security_id"],
                          scheduled_date=r["scheduled_date"]) for r in events)
        path = auction / "market" / day
        path.mkdir(parents=True)
        write(path / "marks.csv", signal)
        write(path / "closes.csv", [r for r in prices if r["date"] == signal[0]["next_session"]])
        path = rights / "market" / day
        path.mkdir(parents=True)
        handoff(src / "events.csv", path / "events.csv")
    write(ledger / "marks.csv", marks)
    write(ledger / "closes.csv", closes)
    write(ledger / "planned_dates.csv", plans)
    return auction, fee, rights, ledger


def archive(folder, end):
    auction, fee, rights, ledger = prepare_window(folder, end)
    call(program("terra_a"), auction, folder / "auction")
    fills = folder / "auction/fills.csv"
    for dest in (fee, rights):
        handoff(fills, dest / "archive_fills.csv")
    call(program("terra_a", wave=R20), fee, folder / "fee")
    call(program("terra_b"), rights, folder / "rights")
    for file in (fills, folder / "fee/expected_cost.csv", folder / "rights/events.csv"):
        handoff(file, ledger / file.name)
    call(program("sol_2"), ledger, folder / "ledger")
    call(program("sol_2", "check"), ledger, folder / "ledger", "--proof", folder / "plans.csv")
    validate_window(folder, end)


def validate_window(folder, end):
    cutoff = end == JAN
    ledger, data = folder / "ledger", folder / "ledger-in"
    for name, cols in (("marks", "signal"), ("closes", "date"), ("calendar", "date"),
                       ("fills", "execution"), ("expected_cost", "execution"), ("events", "date")):
        require(all(r[cols] <= end for r in read(data / (name+".csv"))), (name, end))
    trades = read(data / "fills.csv")
    same(trades, dated(read(OLD / "archive_fills.csv"), "execution", end),
         TRADE, ("archived_fill", "fill_price_usd"), "fills")
    same(read(data / "expected_cost.csv"), dated(read(OLD / "expected_cost.csv"), "execution", end),
         TRADE, ("commission_usd",), "fees")
    events = read(data / "events.csv")
    same(events, dated(read(R21 / "all_events.csv"), "date", end), EVENT, ("amount_usd",), "events")
    require(len(events) == (21 if cutoff else 24), "events")
    plans = read(folder / "plans.csv")
    # Sol 2 дает опись на сигнал, Terra B на конец окна
    fields = (*RIGHT, "scheduled_date", "amount_usd")
    opened = index(plans, RIGHT)
    require(len(plans) == 9 and all(r["signal"] == JAN for r in plans), "signal plans")
    payments = index([r for r in events if r["date"] > JAN and r["type"] == "dividend_payment"], RIGHT)
    require(payments.keys() <= opened.keys(), "orphan payment")
    bridge, wanted = [], []
    for key, row in sorted(opened.items()):
        paid = payments.get(key)
        if paid:
            require((row["scheduled_date"], Q(row["amount_usd"])) ==
                    (paid["date"], Q(paid["amount_usd"])), ("payment", key))
        else:
            wanted.append(projected(row, fields))
        bridge.append(dict(row, paid_date=paid["date"] if paid else "",
                           status="PAID_IN_MODEL" if paid else "OPEN"))
    match = [projected(r, fields) for r in read(folder / "rights/open_rights.csv")]
    same(wanted, match, RIGHT, ("amount_usd",), "open")
    require(len(match) == (9 if cutoff else 6), end)
    write(folder / "bridge.csv", bridge)
    rows = read(ledger / "expected_daily.csv")
    require(len(rows) == (66 if cutoff else 69), "daily")
    same(rows, dated(read(OLD / "expected_daily.csv"), "date", end),
         ("book", "date"), set(rows[0])-{"book", "date"}, "daily")
    same(read(ledger / "holdings.csv"), read(OLD / "instruments.csv"),
         KEY, ("held_shares", "mark_usd"), "holdings")


def check_prefix(part, full):
    for name in ("state.csv", "holdings.csv"):
        require((part / "ledger" / name).read_bytes() == (full / "ledger" / name).read_bytes(), name)
    for name, field in (("ledger/expected_daily.csv", "date"), ("rights/events.csv", "date"),
                        ("auction/fills.csv", "execution"), ("fee/expected_cost.csv", "execution")):
        require(read(part / name) == dated(read(full / name), field, JAN), ("prefix", name))


def prepare_astra(destination):
    # В описи Astra закреплена дорожная карта именно на старте R21
    script = program("astra", "prepare")
    folder = script.parent.relative_to(ROOT)
    spec = json.loads((script.parent / "inputs.json").read_text())
    rev = json.loads((HERE / "inputs.json").read_text())["trees"]["astra"]["commit"]
    files = [Path(name) for name in spec["sha256"] if name != spec["check_only"]]
    files.extend(folder / f for f in ("prepare.py", "common.py", "inputs.json"))
    with tempfile.TemporaryDirectory() as tmp:
        for name in files:
            require(not name.is_absolute() and ".." not in name.parts, name)
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(subprocess.check_output(
                ["git", "cat-file", "blob", f"{rev}:{name.as_posix()}"], cwd=ROOT))
        call(Path(tmp) / folder / script.name, destination)


def decisions(work, ledger):
    # Из подготовки R21 берем прогноз, отметки и свидетельство, состояние подает Sol 2
    prepare_astra(work / "fixed-astra")
    call(program("sol_1", "prepare"), ROOT, work / "fixed-sol_1")
    states = index(read(ledger / "state.csv"), KEY[:2])
    held = read(ledger / "holdings.csv")
    require(set(states) == {(m,d) for m in "HBM" for d in DAYS}, "state keys")
    all_targets = []
    for (model, day), state in sorted(states.items()):
        role = "sol_1" if model == "M" else "astra"
        label = model+"_"+day
        template = work / ("fixed-"+role) / (day if model == "M" else label)
        dest = work / (label+"-in")
        dest.mkdir()
        positions = [r for r in held if (r["model"], r["signal"]) == (model, day)]
        same(positions, read(template / "holdings.csv"), KEY, ("held_shares", "mark_usd"), label)
        same([state], read(template / "state.csv"), KEY[:2], set(state) - set(KEY[:2]), label)
        write(dest / "state.csv", [state])
        write(dest / "holdings.csv", positions)
        for file in ("forecast.json", "marks.csv", "faces.json" if model == "M" else "witness.json"):
            handoff(template / file, dest / file)
        call(program(role), dest, work / label)
        targets = read(work / label / "targets.csv")
        require(index(targets, KEY).keys() == index(positions, KEY).keys(), label)
        all_targets.extend(targets)
    orders = work / "control-in"
    orders.mkdir()
    write(orders / "expected_targets.csv", all_targets)
    handoff(ledger / "holdings.csv", orders / "instruments.csv")
    write(orders / "balances.csv", [projected(r, (*KEY[:2], "nav_usd", "settled_usd")) for r in states.values()])
    call(program("sol_1", wave=R20), orders, work / "control")
    same(all_targets, read(OLD / "expected_targets.csv"), KEY, ("target_shares",), "targets")
    same(read(work / "control/expected_orders.csv"), read(OLD / "expected_orders.csv"), KEY,
         ("control_raw_signed", "published_control_sent_signed", "published_control_limit_usd"), "orders")


def money(value):
    scaled = Q(value) * 1000000
    require(scaled.denominator == 1, ("precision", value))
    n = abs(int(scaled))
    sign = "-" if scaled < 0 else ""
    return f"{sign}{n//1000000}.{n%1000000:06d}"


def compare_orders(work):
    states = index(read(work / "control-in/balances.csv"), KEY[:2])
    holdings = index(read(work / "control-in/instruments.csv"), KEY)
    orders = index(read(work / "control/expected_orders.csv"), KEY)
    targets = index(read(work / "control-in/expected_targets.csv"), KEY)
    saved = index(read(OLD / "archive_orders.csv"), KEY)
    require(saved.keys() <= orders.keys() == targets.keys() == holdings.keys(), "order keys")
    packages, changes = [], []
    for (model, date), state in sorted(states.items()):
        keys = sorted(k for k in orders if k[:2] == (model, date))
        reserve, previous = Q(0), Q(0)
        raw_count = count = old_count = holds = changed = 0
        for k in keys:
            old, new, pos, goal = saved.get(k), orders[k], holdings[k], targets[k]
            shares = int(pos["held_shares"])
            raw, sent = int(new["control_raw_signed"]), int(new["published_control_sent_signed"])
            orig = int(old["signed_order"]) if old else 0
            limit = Q(new["published_control_limit_usd"]) if sent else Q(0)
            orig_limit = Q(old["order_limit_usd"]) if old else Q(0)
            if old:
                require((int(old["held_at_signal"]), Q(old["signal_mark_usd"])) ==
                        (shares, Q(pos["mark_usd"])), ("archive holding", k))
            require(int(goal["target_shares"]) == shares + raw, ("target", k))
            holds += goal["rule_status"] == "HOLD"
            raw_count += raw != 0
            count += sent != 0
            old_count += orig != 0
            cost = max(0, sent) * limit * ONE
            former = max(0, orig) * orig_limit * ONE
            reserve += cost
            previous += former
            if (sent, limit) != (orig, orig_limit):
                changed += 1
                changes.append(dict(model=model, signal=date, security_id=k[2], held=shares,
                                    rule=goal["rule_status"], target=goal["target_shares"],
                                    archive_order=orig, raw=raw, control_order=sent,
                                    reserve_delta_usd=money(cost-former)))
        cash = Q(state["settled_usd"])
        require(reserve <= cash and previous <= cash, ("cash", model, date))
        packages.append(dict(model=model, signal=date, targets=len(keys), hold=holds,
                             raw_orders=raw_count, control_orders=count, archive_orders=old_count,
                             changed=changed, settled_usd=money(cash), archive_reserve_usd=money(previous),
                             control_reserve_usd=money(reserve), control_free_usd=money(cash-reserve)))
    return packages, changes


def assemble(work):
    verify_sources()
    part, full = work / "prefix", work / "full"
    archive(part, JAN)
    decisions(work, part / "ledger")
    packages, changes = compare_orders(work)
    # Полный расчет выполняем после выдачи контрольных количеств на срезе по январь
    archive(full, END)
    check_prefix(part, full)
    report = work / "report"
    report.mkdir()
    write(report / "packages.csv", packages)
    write(report / "changes.csv", changes)
    handoff(full / "bridge.csv", report / "rights.csv")
    outputs = []
    for cut in ("prefix", "full"):
        for name in ("auction/fills", "fee/expected_cost", "rights/events", "rights/open_rights",
                     "ledger/expected_daily", "ledger/state", "ledger/holdings", "plans"):
            outputs.append(f"{cut}/{name}.csv")
    outputs.extend(("control-in/expected_targets.csv", "control/expected_orders.csv"))
    write(report / "outputs.csv", [dict(file=f, rows=len(read(work/f)), sha256=sha(work/f)) for f in outputs])
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Сохранить проход в новом каталоге")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as scratch:
        work = Path(scratch)
        if args.out:
            args.out.mkdir()
            work = args.out
        report = assemble(work)
        if not args.out:
            for file in report.iterdir():
                require(sha(file) == sha(HERE / file.name), file.name)
        print("PASS 30/67 archive orders, 21/24 events, 9/6 open rights, 66/69 valuations")
        print("PASS 6 states, 106 targets, 64 control orders, no control executions")


if __name__ == "__main__":
    main()
