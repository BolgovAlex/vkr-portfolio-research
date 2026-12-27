"""Проверка сопоставимых сумм после объединения ролей"""
from pathlib import Path
import csv
import json

HERE=Path(__file__).resolve().parent
P=HERE.parent/"r77/results"


def need(ok,*keys):
    if not ok:
        raise ValueError(keys)


def read(name):
    with (HERE/"inputs"/(name+".csv")).open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def summary(name):
    return json.loads((P/name/"output/summary.json").read_bytes())


def compare():
    astra=summary("astra")
    ledger=summary("sol_2")
    for item in read("coverage"):
        pair=item["pair"]
        other=astra["pairs"][pair]
        need(other["completed_mass"]==item["both_complete_mass"] and
             other["missing_mass"]==item["unknown_mass"] and
             other["p_x_lower"]==[item["p_left_lower_min"],item["p_left_lower_max"]] and
             other["annual_status"]=="UNKNOWN",pair,"coverage")
    cuts={}
    for view in ledger["views"]:
        for j,snapshot in view["regimes"].items():
            for pair,entry in snapshot["pairs"].items():
                if entry["status"]!="OK":
                    continue
                key=(j,view["end_date"],pair)
                need(cuts.setdefault(key,entry)==entry,key,"two views")
    checks=read("comparisons")
    for r in checks:
        key=(r["regime"],r["date"],r["pair"])
        entry=cuts.pop(key)
        need(entry["difference_micro"]==dict(price=int(r["price_micro"]),earned=int(r["earned_micro"]),
             fee_effect=-int(r["extra_fee_micro"]),net=int(r["gap_micro"])),key,"dollars")
        need(entry["difference_log_bp"]["net"]==r["log_diff_bp"],key,"log")
        if r["scope"]=="annual":
            need(astra["observed_B_H"]["diff_micro"]==int(r["gap_micro"]),key,"annual")
    need(not cuts,"unmatched")
    print("MATCH 3 paired probabilities and",len(checks),"linked comparisons")
    # При строго заданных трех сравнениях достаточно проверить транзитивность
    # в каждом режиме. Равные капиталы можно упорядочить по приоритету B, H, M
    from itertools import product
    orders = [(x,y,z) for x,y,z in product((0,1),repeat=3) if y+z-1<=x<=y+z]
    joint = {tuple(v0+4*v1+4*v2 for v0,v1,v2 in zip(a,b,c,strict=True))
             for a,b,c in product(orders,repeat=3) if c[2]==0}
    cross = set(product(*({v[i] for v in joint} for i in range(3))))
    weak = {(x,y,z) for x,y,z in cross if y+z-9<=x<=y+z}
    published = astra["joint"]
    need(published["pair_sequence"]==["B-M","H-M","B-H"],"order")
    need(len(joint)==published["joint_triples"] and len(cross)==published["independent_triples"]
         and len(weak)==published["elementary_consistent"],"joint")
    from fractions import Fraction
    missing = {tuple(str(Fraction(v,9)) for v in t) for t in weak-joint}
    need(missing==set(map(tuple,published["elementary_but_unreachable"])),"excluded")
    print("MATCH",len(joint),"attainable triples out of",len(cross))
    lots = summary("sol_1")
    claims = summary("sol_3")
    price = summary("sol_4")
    saved = {(r["regime"],r["model"]):r for r in lots["paths"]}
    marks = {(r["regime"],r["model"]):r for r in price["paths"]}
    need(set(saved)==set(marks) and len(saved)==9,"paths")
    for k,item in saved.items():
        need(item["last_verified"]==marks[k]["last_verified"] and
             item["transitions"]==marks[k]["sessions"],k,"session")
        year = item["terminal_micro"] is not None
        expected = ("COMPLETE","COMPLETE","OK") if year else ("UNKNOWN","REQUIRED_EXIT","UNKNOWN")
        need((item["year_status"],marks[k]["status"],marks[k]["terminal_status"])==expected,k,"status")
        if year:
            need(item["transitions"]==252 and item["terminal_micro"]==item["last_nav_micro"],k,"end")
    with (P/"sol_4/output/blocked_orders.csv").open(newline="",encoding="utf-8") as f:
        rows=list(csv.DictReader(f))
    offers = {}
    groups = {}
    for q in rows:
        k = q["regime"],q["signal"],q["date"],q["security_id"]
        groups.setdefault(k,set()).add(q["model"])
        need((*k,q["model"]) not in offers,k,"duplicate")
        offers[*k,q["model"]] = q
        need(sum(Fraction(q[field+"_bp"]) for field in ("nominal_move","mode_move","rounding"))
             ==Fraction(q["conditional_move_bp"])==-Fraction(10000*(int(q["mark_cents"])-
                int(q["close_cents"])),int(q["mark_cents"])),k,"price")
    need(groups=={(r["regime"],r["signal"],r["date"],r["security_id"]):set(r["refused_models"])
                  for r in lots["refused_keys"]},"holdings")
    observed = {(r["regime"],r["model"]):r for r in read("stops")}
    for stop in claims["stops"]:
        j,m,d = stop["regime"],stop["model"],stop["date"]
        item = observed.pop((j,m))
        need(d==saved[j,m]["last_verified"]==item["date"] and
             int(item["nav_micro"])==saved[j,m]["last_nav_micro"],j,m,"stop")
        for field in ("cash","rights","unsettled","stock","nav"):
            name = "equity" if field=="stock" else field
            need(int(item[name+"_micro"])==stop["values"][field+"_micro"],j,m,field)
        need(int(item["blocked_micro"])==sum(r["retained_micro"] for r in stop["refused"]),j,m,"kept")
        for r in stop["refused"]:
            q = offers.pop((j,r["signal"],d,r["security_id"],m))
            need(r["retained_shares"]==int(q["shares"]) and
                 r["close_cents"]==int(q["close_cents"]) and r["limit_cents"]==int(q["limit_cents"])
                 and r["fee_micro"]==r["new_unsettled_micro"]==r["trade_cash_micro"]==0,j,m,"order")
    need(not offers and not observed,"unmatched stops")
    pair = claims["terminal_pair"]
    need(pair["accrual_gap_micro"]==astra["observed_B_H"]["diff_micro"] and
         pair["payment_only_gap_micro"]-pair["accrual_gap_micro"]==
         pair["H"]["rights_micro"]-pair["B"]["rights_micro"],"terminal rights")
    print("MATCH",len(rows),"refused sales across",len(groups),"prices, stops and rights")


if __name__=="__main__":
    compare()
