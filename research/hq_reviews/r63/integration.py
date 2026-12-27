"""Совместный разбор пяти результатов на завершенных днях. Без команд и новых путей"""
from collections import Counter
import csv
from decimal import Decimal as D
from importlib.util import module_from_spec,spec_from_file_location
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
OLD = HERE.parent/"r62"
FIXED = HERE/"fixed"
END = "2020-04-30"
ROLES = ("astra","sol_1","sol_2","sol_3","sol_4")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def read(path):
    with path.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write(folder, name, rows):
    with (folder/(name+".csv")).open("x",encoding="utf-8",newline="") as out:
        writer = csv.DictWriter(out,fieldnames=rows[0].keys(),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def use(role):
    spec = spec_from_file_location("r62_"+role,OLD/"results"/role/"adapter.py")
    mod = module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod.analyze


def exercise(out):
    answers,cases = {},[]
    with TemporaryDirectory() as tmp:
        altered = Path(tmp)/"bad"
        shutil.copytree(FIXED,altered)
        f = altered/"daily.csv"
        lines = f.read_text().splitlines()
        f.write_text("\n".join(s for s in lines if not s.startswith("M,2020-04-30,"))+"\n")
        gap = Path(tmp)/"gap"
        shutil.copytree(FIXED,gap)
        (gap/"daily.csv").write_text("\n".join(s for s in lines if s.split(",")[1]!="2020-04-15")+"\n")
        for role in ROLES:
            call = use(role)
            for tag,folder,day in (("quarter",FIXED,"2020-03-31"),("partial",FIXED,"2020-04-17"),
                                   ("missing",altered,END),("gap",gap,END),("observed",FIXED,END)):
                res = call(folder,day)
                json.dumps(res,allow_nan=False)
                cutoff = {"missing":"2020-04-29","gap":"2020-04-14"}.get(tag,day)
                missing = cutoff!=day
                require(res["end"]==cutoff and
                        res["status"]==("UNKNOWN" if missing else "OK") and
                        bool(res["issues"])==missing,role+"/"+tag+"/"+str(res["issues"][:1]))
                if tag=="quarter":
                    require(res==call(OLD/"fixed",day),role+"/FUTURE")
                if tag=="observed":
                    answers[role] = res
                cases.append(dict(role=role,case=tag,requested=day,end=res["end"],status=res["status"],
                                  issue=res["issues"][0]["key"] if missing else ""))
    write(out,"checks",cases)
    return [answers[r] for r in ROLES]


def by_date(data):
    index = {(r["model"],r["date"]):r for r in data}
    require(len(index)==len(data)==252,"DAILY_KEYS")
    return index


def joint(out):
    out.mkdir()
    forecasts,attribution,risk,money,depth = exercise(out)
    daily = by_date(read(FIXED/"daily.csv"))
    a,b,c = [by_date(obj["rows"][key]) for obj,key in
             ((attribution,"daily"),(risk,"daily"),(money,"daily_liquidity"))]
    for key,r in daily.items():
        require(int(r["nav"])==a[key]["nav_micro"]==b[key]["nav_micro"]==c[key]["nav_micro"] and
                int(r["price"])==a[key]["price_micro"] and
                int(r["earned"])==a[key]["earned_micro"]==c[key]["earned_micro"] and
                int(r["fee"])==-a[key]["commission_micro"] and int(r["buy"])==b[key]["buy_micro"] and
                int(r["sell"])==b[key]["sell_micro"] and int(r["cash"])==c[key]["cash_micro"] and
                int(r["rights"])==c[key]["open_rights_micro"] and
                int(r["pending"])==c[key]["pending_sales_micro"] and int(r["equity"])==c[key]["equity_micro"],key)
    for r in forecasts["rows"]["coverage"]:
        require(r["exit"]<=END and r["nav_micro"]==int(daily[r["model"],r["entry"]]["nav"]),"WEIGHT")
    assets = {(r["model"],r["date"],r["security_id"]):int(r["shares"]) for r in read(FIXED/"positions.csv")}
    for r in forecasts["rows"]["assets"]:
        require(assets.get((r["model"],r["entry"],r["security_id"]),0)==r["shares"],"ASSET")
    write(out,"loss",[dict(basis=k,intervals=forecasts["summary"]["intervals"],
                      history_bp=v["history_bp"],boosted_bp=v["boosted_bp"],delta_bp=v["delta_bp"])
                      for k,v in forecasts["summary"]["effects"].items() if k in ("EQUAL","H","B","M")])
    measured = read(HERE/"study/months.csv")[-1]
    for r in attribution["rows"]["pairs"]:
        require(abs(D(measured[r["pair"]])-D(r["net_log_bp"]))<D("1e-12"),"LOG_GROWTH")
        if r["pair"]=="B-M":
            for col in ("price","earned","net","commission"):
                key = "fee" if col=="commission" else col
                require(int(measured["BM_"+key+"_micro"])*(-1 if key=="fee" else 1)==r[col+"_micro"],key)
    write(out,"differences",attribution["rows"]["pairs"])
    write(out,"sampling",risk["rows"]["sampling"])
    write(out,"reserves",money["rows"]["reserve_thresholds"])
    write(out,"per_issue",attribution["rows"]["pair_securities"])
    april = {}
    for r in attribution["rows"]["security_days"]:
        if r["date"]<="2020-03-31":
            continue
        key = r["model"],r["security_id"]
        rec = april.setdefault(key,dict(model=key[0],security_id=key[1],first=r["date"],
             before=r["shares_before"],after_first=r["shares_after"],price_micro=0,earned_micro=0,
             commission_micro=0,net_micro=0,net_log_bp=D(0)))
        rec["last"] = r["date"]
        rec["end_shares"] = r["shares_after"]
        for col in ("price_micro","earned_micro","commission_micro","net_micro","net_log_bp"):
            rec[col] += D(r[col]) if col=="net_log_bp" else r[col]
    april_gap = sum(r["net_log_bp"]*(1 if m=="B" else -1) for (m,_),r in april.items() if m!="H")
    require(abs(april_gap-D(read(HERE/"study/months.csv")[-2]["B-M"]))<D("1e-12"),"APRIL")
    write(out,"april",[april[k] for k in sorted(april)])
    orders = {(r["model"],r["date"],r["security_id"]):r for r in read(FIXED/"orders.csv")}
    seen = Counter()
    for r in depth["rows"]["order_book.csv"]:
        key = r["model"],r["date"],r["security_id"]
        seen[key,r["first_level_base_shares"]] += 1
        ref = orders[key]
        require(abs(int(ref["order"]))==r["submitted_shares"]==r["filled"]+r["unfilled"] and
                abs(int(ref["fill"]))==r["recorded_fill_shares"] and
                int(ref["fee_micro"])==r["recorded_fee_micro"] and
                (int(ref["order"])>0)==(r["side"]=="buy") and
                int(ref["close_cents"])==r["close_cents"] and int(ref["limit_cents"])==r["limit_cents"],key)
    require(len(orders)==142 and seen==Counter((key,n) for key in orders for n in (5,25,100)),"ORDERS")
    write(out,"ladder",[r for r in depth["rows"]["book_totals.csv"] if r["scope"]=="PERIOD"])
    print("MATCH 5 analyses, 252 daily valuations, 142 orders at 3 depths, 3 log and USD bridges")


if __name__=="__main__":
    joint(Path(sys.argv[1]))
