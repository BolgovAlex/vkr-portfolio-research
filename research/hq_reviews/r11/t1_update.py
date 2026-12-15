"""Join the published U2 and T1 receipts to the fixed, pre-2022 aggregates."""
import argparse
import csv
import gzip
import io
import json
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

DATES = ("2017-03-31", "2018-04-30", "2020-12-31")
METHODS = ("kelly", "markowitz")
B0 = "2018-04-30/0/"
PRIORITY = (B0+"kelly/base", "2020-12-31/0/kelly/pair_24")
T1_PINS = {
    "results.json": "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58",
    "inputs.json": "ee686767d3db21fec8de292228fa55c1311a44ff2db3bac8290a638a71c34a32",
    "independent-review.json": "f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path, digest):
    raw = path.read_bytes()
    require(sha256(raw).hexdigest() == digest, path)
    return raw


def hash_record(row):
    raw = json.dumps(row, sort_keys=True, indent=2, allow_nan=False) + "\n"
    return sha256(raw.encode()).hexdigest()


def fmt(x):
    return f"{Decimal(x.numerator)/Decimal(x.denominator):.6f}"


def load(base, u2, t1):
    folder = t1 / "research/algorithm_growth/m05_t1_r10"
    raw = [read(folder / "evidence" / k, v) for k, v in T1_PINS.items()]
    blob = read(u2 / "M05_U2/classification.csv", "85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599")
    report, inputs, review = map(json.loads, raw)
    for name, field in (("replay_selected.py", "adapter_sha256"), ("ledger_witness.py", "witness_code_sha256"),
                        ("review/review_ledger.py", "independent_review_code_sha256")):
        read(folder / name, inputs[field])
    require(report["independent_review_sha256"] == T1_PINS["independent-review.json"], "T1 review")
    require(inputs["adapter_revision"] == review["reviewed_revision"] ==
            "18e89a41a3443a4f13a6cba834c1f00c0eb62b14", "adapter")
    flat = list(csv.DictReader(io.StringIO(blob.decode("utf-8"))))
    table = {r["key"]: r for r in flat}
    require(len(flat) == len(table) == 90, "U2 rows")
    source = base / "research/algorithm_growth/annual_joint_caps"
    def snapshot(file):
        return json.loads(gzip.decompress(read(source / file, inputs["locked_inputs_sha256"][file])))
    runs = snapshot("transfer/paths.json.gz")
    runs[DATES[2]] = snapshot("paths.json.gz")
    require(set(runs) == set(DATES), "dates")
    archives = {}
    seen = defaultdict(list)
    for day, scenarios in runs.items():
        require(len(scenarios) == 3, day)
        for mode, scenario in enumerate(scenarios):
            require(mode == scenario["mode"] and Q(scenario["market"]["weight"]) == Q((1,4,4)[mode],9), day)
            for method in METHODS:
                records = scenario["results"][f"conservative/{method}/20"]
                require(set(records) == {"base","pair_12","pair_34","pair_13","pair_24"}, "masks")
                for mask, a in records.items():
                    key = f"{day}/{mode}/{method}/{mask}"
                    r = table[key]
                    require(a["complete"] and a["marks"] == 253 and r["actual"] == "UNKNOWN", key)
                    require(a["trace_sha256"] == r["trace_sha256"], key)
                    require(Q(a["nav_usd"]) == Q(r["nav"]) == 100000-Q(r["L"]), key)
                    require(Q(a["retained_equity_usd"]) == Q(r["E"]), key)
                    require(Q(a["fees_usd"]) == Q(r["C"]) == Q(r["V"])*Q(3,10000), key)
                    require(Q(r["t"]) == 10000-Q(r["L"])-Q(26,125)*Q(r["E"]), key)
                    require(Q(r["cap"]) == min(Q(r["nav"])-Q(r["E"]), 2*Q(r["S0"])) > 2400, key)
                    require(2*Q(r["S0"]) == Q(r["V"])-Q(r["E"])-Q(r["L"])+Q(r["C"]), key)
                    archives[key] = a
                    seen[r["trace_sha256"]].append(key)
    require(set(archives) == set(table) and len(seen) == 85, "all keys")
    for group in seen.values():
        require(all(archives[k] == archives[group[0]] for k in group), "inconsistent hash")
        if len(group) > 1:
            require(all(k.startswith("2020-12-31/") and "/markowitz/" in k for k in group), "duplicate")
    return table, report, review


def reconcile(table, report, review):
    require(report["status"] == review["status"] == "VERIFIED", "review")
    require(report["period"] == review["window"] == [DATES[1], "2019-05-01"], "dates")
    require((report["mode"], report["profile"], report["equity_cap"]) == (0,"conservative",20), "scope")
    names = report["replayed_books"]
    require(names == ["kelly-pair_24","kelly-pair_34","markowitz-pair_24"], "T1 names")
    state = dict(ledger_calls=names, pending=None, status="VERIFIED", verified=names)
    require(hash_record(state) == report["run_status_sha256"], "T1 run")
    require(review["daily_component_rows"] == report["daily_rows_independently_reconciled"] == 759, "daily")
    accepted = []
    for name, a in zip(names, report["results"], strict=True):
        key = B0 + name.replace("-", "/")
        r, z = table[key], review["books"][name]
        require(a["book"] == name and z["daily_rows"] == 253, key)
        require(z["trace_sha256"] == a["trace_sha256"] == r["trace_sha256"], key)
        require(z["witness_sha256"] == a["witness_sha256"], key)
        receipt = {k:v for k,v in a.items() if k not in ("book","witness_sha256","witness_bytes","trace_bytes")}
        require(hash_record(receipt) == z["author_outcome_sha256"], "individual summary")
        require(z["nav_neutral_mutation_rejected"] and a["passes_terminal_stress"] and z["passes"], key)
        for field, column in (("cash","settled_cash_usd"),("equity","marked_positions_usd"),
                              ("rights","dividend_receivables_usd"),("unsettled_sales","unsettled_sales_usd"),
                              ("nav","nav_usd"),("fees","fees_usd"),("turnover","turnover_usd"),
                              ("slack","slack_usd"),("rights_paid","paid_dividends_usd")):
            require(Q(z[field]) == Q(a[column]), column)
        require(z["claims_accrued"] == z["claims_paid"] == a["paid_claims"], "claims")
        require(z["claims_open"] == a["open_claims"] == 0, "open")
        require(Q(z["rights_accrued"]) == Q(z["rights_paid"]), "payments")
        require(all(Q(z[f]) == 0 for f in ("rights","unsettled_sales","locked_cash_at_terminal",
                                            "locked_economic_value_in_equity")), "residuals")
        nav, equity, fee, gross = (Q(r[k]) for k in ("nav","E","C","V"))
        require((nav,equity,fee,gross) == tuple(Q(z[k]) for k in ("nav","equity","fees","turnover")), "amounts")
        paid = Q(z["rights_paid"])
        sales = Q(r["S0"]) - paid/2
        buys = gross-sales
        require(100000 - buys + sales - fee + paid == Q(z["cash"]) == nav-equity, "cash")
        loss = 100000-nav+Q(26,125)*equity
        require(Q(a["loss_after_writeoff_usd"]) == Q(a["loss_before_writeoff_usd"]) == loss, key)
        require(Q(z["slack"]) == Q(r["t"]) == 10000-loss > 0, "pass")
        print(name, "R=0, implied buys/sales, loss, slack", *map(fmt,(buys,sales,loss,10000-loss)))
        accepted.append(key)
    return accepted


def inspect(table, known):
    left = set(table) - set(known)
    unique = {table[k]["trace_sha256"] for k in left}
    require(len(left) == 87 and len(unique) == 82, "remaining")
    print("verified keys 3, UNKNOWN keys 87, distinct remaining hashes 82")
    for p, count in [(3,0),(4,0),(5,2)]:
        gaps = set()
        for k in left:
            r = table[k]
            U = Q(2*p,200+p)*(Q(r["S0"])+Q(r["E"]))
            require(U == Q(r["U"+str(p)]), "upper")
            if U > Q(r["t"]):
                gaps.add(k)
        require(len(gaps) == count and (not gaps or gaps == set(PRIORITY)), "rho")
        print("hypothetical rho",p,"percent: unclassified",len(gaps))
    # With all q available, each atom has > 1% in at least one law at q=1/2.
    # Comparing all affine lines at the two ends suffices to prove this ranking.
    first = known + [PRIORITY[0]]
    for x in (Q(0), Q(1,100), Q(657602219,6694224000)):
        loss = {k: Q(r["L"])+(1+4*x)*Q(r["E"])/5 for k,r in table.items()}
        ranking = sorted(loss, key=loss.get, reverse=True)
        require(ranking[:4] == first and all(loss[ranking[j]] > loss[ranking[j+1]] for j in range(4)), "order")
        require(loss[first[0]] == Q("9342.397781")+x*Q("6694.224"), "known envelope")
        require(loss[first[3]] == Q("7627.846684")+x*Q("6819.584"), "unknown envelope")
        print("eps", x, "D limits after 0,1,2,3 zero observations", *(fmt(10000-loss[k]) for k in first))
    groups = defaultdict(list)
    for k in sorted(left):
        groups[table[k]["trace_sha256"]].append(k)
    def order(k):
        if k in PRIORITY:
            return (0, PRIORITY.index(k))
        return ((DATES[1], DATES[0], DATES[2]).index(k.split("/")[0])+1, k)
    stream = io.StringIO()
    out = csv.writer(stream, lineterminator="\n")
    out.writerow(["batch","key","trace_sha256","same_digest_rows","slack_usd_at_1pct","status_before_T2"])
    for k in sorted(left,key=order):
        digest = table[k]["trace_sha256"]
        out.writerow(["P" if k in PRIORITY else {DATES[0]:"A",DATES[1]:"B",DATES[2]:"C"}[k.split("/")[0]],
                      k,digest,len(groups[digest]),fmt(Q(table[k]["t"])),"UNKNOWN"])
    return stream.getvalue().encode("ascii")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base",type=Path)
    cli.add_argument("u2",type=Path)
    cli.add_argument("t1",type=Path)
    cli.add_argument("--out",type=Path,help="write to a new file instead of checking the attached queue")
    opt = cli.parse_args()
    table, report, review = load(opt.base,opt.u2,opt.t1)
    raw = inspect(table,reconcile(table,report,review))
    if opt.out:
        with opt.out.open("xb") as file:
            file.write(raw)
    else:
        require(raw == Path(__file__).with_name("t2_queue.csv").read_bytes(), "queue mismatch")
    print("t2_queue.csv", sha256(raw).hexdigest())
