"""Сверка R19 на зафиксированных состояниях до подачи"""
import argparse
import csv
import hashlib
import io
import json
import subprocess
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction as F
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
META = json.loads((HERE / "inputs.json").read_bytes())
HQ = "research/hq_reviews"
A27 = "research/mop_dynamic_policy/daily_exposure_a27/output"
SERIES = {"B": "B", "C": "H", "D": "M"}
PREFIX = {"B": "B", "H": "H_C", "M": "M_D"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def trees():
    git("merge-base", "--is-ancestor", META["integrated"], "HEAD")
    for item in META["trees"].values():
        path, rev = item["path"], item["commit"]
        git("merge-base", "--is-ancestor", rev, META["integrated"])
        require(git("rev-parse", rev+":"+path) == git("rev-parse", "HEAD:"+path)
                == item["tree"], path)
        require(git("rev-list", "--reverse", META["assignment"]+".."+rev).splitlines()[0]
                == item["protocol"], path)
        git("diff", "--exit-code", "HEAD", "--", path)


def read(source, stem):
    folder = META["trees"].get(source, {}).get("path", source)
    name = folder + "/" + stem + ".csv"
    raw = (ROOT / name).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == META["sha256"][name], name)
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))


def index(rows, *columns):
    result = {}
    for row in rows:
        key = tuple(row[c] for c in columns)
        require(key not in result, key)
        result[key] = row
    return result


def usd(x):
    value = F(x) * 1_000_000
    require(value.denominator == 1, x)
    return format(Decimal(value.numerator).scaleb(-6), ".6f")


def inside(interval, amount):
    left, right = interval[1:-1].split(",")
    return (interval[0] == "[" and interval[-1] == ")" and F(left) <= amount
            and (right == "inf" or amount < F(right)))


def reserve(qty, limit):
    if qty <= 0:
        return F(0)
    require(F(limit) > 0, "цена покупки")
    return qty * F(limit) * F(10003, 10000)


def orders():
    key = ("model", "signal", "security_id")
    old = index((r for r in read(HQ+"/r17", "packets") if r["rule"] == "archive"), *key)
    lots = index(read("sol_1", "output/lots"), *key)
    volume = index((dict(r, model=SERIES[r["series"]]) for r in read("terra_a", "inputs")), *key)
    require(len(old) == 666 and set(old) == set(lots) and len(volume) == 465, "состав")
    groups, changes = defaultdict(list), []
    for k, lot in sorted(lots.items()):
        model, signal, issue = k
        a, b = int(lot["archive_sent_signed"]), int(lot["published_control_sent_signed"])
        require(a == int(old[k]["sent"]) and int(lot["held_shares"]) == int(old[k]["held"])
                and lot["cash_status"] == "IMPLIED", k)
        require(min(0, a) <= b <= max(0, a), ("новая подача", k))
        require((k in volume) == bool(a), k)
        if not a:
            continue
        v = volume[k]
        require(int(v["signed_order"]) == a and v["strict_status"] == "UNKNOWN", k)
        require(F(old[k]["limit"]) == F(lot["archive_limit_usd"]), k)
        if b:
            require(F(lot["published_control_limit_usd"]) == F(old[k]["limit"]), k)
        x, y = reserve(a, old[k]["limit"]), reserve(b, lot["published_control_limit_usd"])
        groups[model, signal].append((issue, v["lag"], v["lag_status"], a, b, x, y))
        if a != b:
            changes.append(dict(model=model, signal=signal, security_id=issue, ticker=lot["ticker"],
                                archive_sent=a, control_sent=b, lag_status=v["lag_status"],
                                released_usd=usd(x-y)))
    require(len(changes) == len(groups) == 36, "изменения")
    return groups, changes


def packets(groups):
    limits = index((r for r in read(HQ+"/r17", "limits")
                    if r["rule"] == "archive" and r["scenario"] == "start"), "model", "signal")
    marks = index(read(A27, "initial") + read(A27, "daily"), "book", "date")
    balances = index((dict(r, model=SERIES[r["series"]]) for r in read(HQ+"/r18", "cash")),
                     "model", "signal")
    states = index(read("sol_1", "output/states"), "model", "signal")
    coverage = index(read("terra_a", "packages"), "policy", "signal")
    require(set(groups) == set(limits) == set(balances) == set(states) == set(coverage), "36 ключей")
    result, released = [], {}
    for k, rows in sorted(groups.items()):
        model, signal = k
        mark, state, start = marks[k], states[k], limits[k]
        nav, cash = F(mark["archive_nav_usd"]), F(mark["archive_settled_usd"])
        require(mark["proof"] == "exact" and mark["signal"] == "1"
                and nav == F(start["nav_usd"]) == F(mark["rebuilt_nav_usd"])
                and cash == F(start["cash_usd"]) == F(mark["rebuilt_settled_usd"]), k)
        require(state["status"] == "VERIFIED" and all(inside(state[name+"_cash_interval"], cash)
                for name in ("archive", "control", "joint")), ("касса", k))
        if state["exact_nav_usd"]:
            require(nav == F(state["exact_nav_usd"]), k)
        if state["mathematical_nav_interval"]:
            require(inside(state["mathematical_nav_interval"], nav), k)
        old, new = sum(r[5] for r in rows), sum(r[6] for r in rows)
        require(old == F(start["sent_reserve_usd"]) and cash-old ==
                F(balances[k]["cash_after_reserve_usd"]) and new <= old <= cash, k)
        released[k] = old - new
        line = dict(model=model, signal=signal, nav_usd=usd(nav), settled_usd=usd(cash),
                    rights_usd=usd(mark["archive_rights_usd"]), archive_reserve_usd=usd(old),
                    control_reserve_usd=usd(new), archive_free_usd=usd(cash-old),
                    control_free_usd=usd(cash-new), released_usd=usd(old-new))
        for mode, col in (("archive", 3), ("control", 4)):
            counts = Counter(r[2] for r in rows if r[col])
            total, q, late = sum(counts.values()), counts["Q_conditional"], counts["Q_late"]
            require(total == int(state[mode+"_orders"]), k)
            if mode == "archive":
                require((total,q,late) == tuple(int(coverage[k][f]) for f in
                        ("denom_count","Q_conditional_count","Q_late_count")), k)
            for name, value in (("orders",total), ("conditional",q), ("late",late),
                                ("other",total-q-late), ("no_usable_q",total-q)):
                line[mode+"_"+name] = value
        result.append(line)
    return result, released


def common_dates(groups):
    dates = index(read("terra_a","dates"), "signal")
    result = []
    require(len(dates) == 12 and set(groups) == set(product("HBM", (s for s, in dates))), "даты")
    for signal, in sorted(dates):
        line = dict(signal=signal)
        for mode, col in (("archive", 3), ("control", 4)):
            entries = {}
            for book in "HBM":
                for row in groups[book, signal]:
                    if row[col]:
                        require(entries.setdefault(row[:2], row[2]) == row[2], row[:2])
            n = sum(v == "Q_conditional" for v in entries.values())
            if mode == "archive":
                require((n,len(entries)) == tuple(int(dates[signal,][k]) for k in
                        ("union_numerator","union_denominator")),signal)
            line[mode+"_keys"] = len(entries)
            line[mode+"_q"] = n
            line[mode+"_missing"] = len(entries)-n
        result.append(line)
    return result


def vector_change(events, vector, scope, budget):
    require(len(events) == 30 and len(vector) <= budget and set(vector) <= events.keys(),
            "состав вектора")
    require(all(type(v) is int and 1 <= abs(v) <= 3 for v in vector.values()), "сдвиги")
    change = F(0)
    for event, row in events.items():
        field = "shift_" + str(vector.get(event, 0))
        require(row["availability_status"] == "KNOWN" and
                (scope == "ALL" or row[field+"_consistent"] == "YES"), event)
        change += F(row[field+"_delta_usd"])
    return change


def cash_test(released, states):
    free = {(r["model"], r["signal"]): F(r["archive_free_usd"]) for r in states}
    ledger = defaultdict(dict)
    for row in read("research/individual_d23", "cash_ledger"):
        selected = ledger[row["signal"], row["delay_sessions"], row["series"]]
        event = row["security_id"] + "@" + row["ex_date_queue"]
        require(event not in selected, event)
        selected[event] = row
    dims = ("signal","delay_sessions","scope")
    at = dims + ("budget_at_most",)
    prior = index(read("research/individual_d23","cash_variants"), *at, "series")
    grid = index(read("terra_b","budget_grid"), *at)
    flags = index(read("terra_b","first_deficit"), *dims)
    witnesses = index(read("terra_b","shared_witness_books"), *at, "series")
    require((len(prior),len(grid),len(flags)) == (8928,2976,96), "сетка денег")
    require(set(flags) == set(product({s for _,s in released}, ("0","1","5","20"),
                                      ("ALL","CONSISTENT"))), "ячейки")
    result, used = [], set()
    for key in sorted(flags, key=lambda a: (a[0],int(a[1]),a[2])):
        signal = key[0]
        line = dict(zip(dims,key))
        changed = 0
        for budget in range(31):
            q = key + (str(budget),)
            row = grid[q]
            require(row["status"] == "COMPLETE", q)
            old, new = {}, {}
            for series, model in SERIES.items():
                item = prior[q+(series,)]
                value = F(item["minimum_conditional_reserve_usd"])
                require(F(item["initial_cash_after_reserve_usd"]) == free[model,signal] and
                        value == F(row[PREFIX[model]+"_lower_reserve_usd"]) and
                        value == F(item["initial_cash_after_reserve_usd"])+F(item["minimum_change_usd"]),q)
                old[model] = value
                new[model] = value + released[model,signal]
                changed += int((value < 0) != (new[model] < 0))
            require(min(old.values()) == F(row["worst_lower_reserve_usd"]),q)
            if budget == 0:
                line.update(archive_zero_min_usd=usd(min(old.values())),
                            control_zero_min_usd=usd(min(new.values())))
            if min(new.values()) < 0 and "first_budget" not in line:
                worst = min(new, key=new.get)
                line.update(first_budget=budget, book=worst, first_min_usd=usd(new[worst]))
                require(str(budget) == flags[key]["first_deficit_budget"] and
                        worst == flags[key]["first_deficit_witness_policy"],q)
                for series, model in SERIES.items():
                    w = q+(series,)
                    example = witnesses[w]
                    used.add(w)
                    require(example["same_shared_vector"] == flags[key]["witness_vector"] and
                            example["policy"] == model, w)
                    delta = vector_change(ledger[signal,key[1],series],
                                          json.loads(example["same_shared_vector"]), key[2], budget)
                    require(delta == F(example["shared_vector_change_usd"]) and
                            F(example["archive_cash_after_reserve_usd"]) == free[model,signal] and
                            free[model,signal]+delta == F(example["shared_vector_reserve_usd"]) and
                            F(example["own_individual_minimum_usd"]) == old[model], w)
                    amount = free[model,signal]+delta+released[model,signal]
                    require(amount >= new[model] and (model != worst or amount == new[model]),w)
                    line["witness_"+model+"_usd"] = usd(amount)
        if "first_budget" not in line:
            require(flags[key]["first_deficit_budget"] == "NO_DEFICIT_THROUGH_30", key)
            line.update(first_budget="NONE_THROUGH_30",book="",first_min_usd="",
                        witness_B_usd="",witness_H_usd="",witness_M_usd="")
        line.update(sign_changes=changed,book_budget_checks=93)
        result.append(line)
    require(used == set(witnesses),"свидетели")
    return result


def control():
    archive = index(read("sol_2","output/archive_checks"), "book","layer")
    attempt = index(read("sol_2","output/stopped_identity"), "book","layer")
    checks = index(read("astra","controls"), "policy","kind","field")
    fields = ("signals","submitted","fills","daily")
    require(set(archive) == set(product("HBM",fields)) and len(attempt)==4 and
            len(checks)==20, "хеши")
    for (model, name), ref in archive.items():
        require(ref["hash_status"] == ref["order_status"] == "PASS" and
                ref["observed_sha256"] == ref["expected_sha256"], (model,name))
        kinds = ("identity",) if model == "M" else ("nominal_prefix","zero_price_replacement")
        for kind in kinds:
            other = checks[model,kind,name]
            require(other["expected"] == ref["expected_sha256"] and
                    (other["sessions"],other["decisions"]) == ("253","12"),kind)
            if model == "M":
                stopped = attempt[model,name]
                require(other["observed"] == stopped["observed_sha256"] != other["expected"]
                        == stopped["expected_sha256"] and other["status"] == stopped["status"]
                        == "STOP",name)
            else:
                require(other["observed"] == other["expected"] and other["status"] == "PASS",kind)


def risk():
    stats = index(read("astra","metrics"), "key")
    paths = index(read("astra","paths"), "policy","scenario")
    require(len(paths)==9, "сценарии")
    tails = {}
    for model in "HBM":
        for i, weight in enumerate((F(1,9),F(4,9),F(4,9))):
            p = paths[model,str(i)]
            require(F(p["weight"]) == weight and p["expected_origin"] == "2019-12-31"
                    and p["expected_terminal"] == "2020-12-30", (model,i))
            if model == "M":
                require(p["status"] == "UNKNOWN" and not p["loss_usd"], (model,i))
                continue
            require((p["status"],p["marks"],p["transitions"],p["decisions"],p["last_reconciled"])
                    == ("PASS","253","252","12","2020-12-30"), (model,i))
            require(F(p["loss_usd"]) == 100000-F(p["nav_usd"]), (model,i))
        if model != "M":
            # На каждом из трех путей масса больше 5%, весь хвост лежит в худшем исходе
            tails[model] = max(F(paths[model,str(i)]["loss_usd"]) for i in range(3))
    tails["B-H"] = tails["B"]-tails["H"]
    for name,value in tails.items():
        row = stats[name,]
        require(row["status"]=="PASS" and F(row["var95_usd"]) == value == F(row["es95_usd"]),name)
    for name in ("M","H-M","B-M"):
        row = stats[name,]
        require(row["status"] == "UNKNOWN" and row["unknown_mass"] == "1"
                and not row["var95_usd"] and not row["es95_usd"],name)
    print("VaR95 = ES95", {k:usd(v) for k,v in tails.items()}, "M UNKNOWN")


def save(name, rows, write):
    out = io.StringIO()
    writer = csv.DictWriter(out, list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    raw = out.getvalue().encode()
    file = HERE / (name+".csv")
    if write:
        file.write_bytes(raw)
    require(file.read_bytes() == raw, name)
    print(name,len(rows),hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--write",action="store_true")
    write = cli.parse_args().write
    trees()
    control()
    risk()
    groups, changes = orders()
    states, released = packets(groups)
    results = dict(packets=states, changes=changes, coverage=common_dates(groups),
                   cash=cash_test(released, states))
    for label, rows in results.items():
        save(label, rows, write)
    print("PASS R19")
