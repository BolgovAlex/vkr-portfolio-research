"""Опись трех прежних выпусков США. Только штатные книги, без вызова расчетного кода"""
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
BASE = "126d30812db1de4948be44498aca8fe1b5fd90ee"
SCHEMA = "3a3949e1753d03886a3d08a9cdeaeb79ea547707"
SOURCES = {
    2019: ("transfer_annual_2019","c83535dae3a10e6c02230a0f84e33d9105534b05","890c8cfc24f042f3b6f1504deead925c986b280ea83628daf0735bcce19eaba0"),
    2020: ("nominal_backtest","ee5dd5f7be0d63f7285c10526b136c9a7ea7215f","99873c97ceb3b88ba49b83c26ba9443a7ad805855af1d8bc84bc813a41ec0e9d"),
    2021: ("transfer_annual_2021","59c6a47cb7ff5d5409344aaa56b740eafc170ce9","a0e2f6ac320692500e91acac0381288da56dabf0d6a4e61ef64ac05c908af09c"),
}
BOOKS = dict(H="historical_standard",B="boosted_standard",M="markowitz_standard")
DAILY = ("nav_usd settled_cash_usd unsettled_sales_usd dividend_receivables_usd "
         "marked_positions_usd position_count receivable_count drawdown").split()
SUMMARY = ("sessions terminal_nav_usd log_growth maximum_drawdown commissions_usd "
           "submitted_lines filled_lines traded_notional_over_mean_nav").split()
ACCOUNTING = ("independent_daily_nav_marks independent_signal_batches independent_fills "
              "maximum_nav_error_usd terminal_nav_usd net_return maximum_drawdown traded_notional_usd "
              "fees_usd released_dividend_claims gross_distributions_usd ending_receivables_usd "
              "ending_unsettled_sales_usd").split()


def need(test, key):
    if not test:
        raise ValueError(key)


def distinct(pairs):
    item = dict(pairs)
    need(len(item)==len(pairs),"duplicate field")
    return item


def source(year):
    folder,blob,want = SOURCES[year]
    name = f"research/mop_dynamic_policy/{folder}/result.json"
    def git(*args):
        return subprocess.check_output(["git",*args],cwd=REPO)
    need(git("rev-parse",BASE+":"+name).decode().strip()==blob,year)
    raw = git("cat-file","blob",blob)
    need(sha256(raw).hexdigest()==want,year)
    part = "branches" if year==2020 else "books"
    return json.loads(raw,object_pairs_hook=distinct,parse_float=Decimal)[part]


def code(value,key,pattern):
    need(type(value) is str and re.fullmatch(pattern,value) and not re.search("202[2-9]",value),key)
    return value


def sid(value):
    return code(value,"identifier",r"CUSIP\.[0-9A-Z]{9}")


def number(value,key):
    text = str(value)
    need(re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?",text) and Decimal(text).is_finite(),key)
    return text


def collect(year,model,book,out):
    info = dict(year=year,model=model)
    def stamp(t):
        need(isinstance(t,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",t) and
             date(year-1,12,31)<=date.fromisoformat(t)<=date(year,12,31),"outside calendar")
        return t
    row = {k:code(book.get(k,"ABSENT"),k,r"[A-Za-z][A-Za-z0-9_+-]{0,80}")
           for k in ("method","forecast","order_policy","status")}
    for label,fields in (("summary",SUMMARY),("accounting",ACCOUNTING)):
        for field in fields:
            row[label+"_"+field] = number(book[label][field],label+"/"+field)
    for field in ("drawdown_peak_date","drawdown_trough_date"):
        row[field] = stamp(book["accounting"][field])
    out["books"].append(dict(**info,**row))
    for daily in book["daily"]:
        out["daily"].append(dict(**info,date=stamp(daily["date"]),
                                 **{f:number(daily[f],f) for f in DAILY}))
    for t,batch in book["signals"].items():
        stamp(t)
        out["signals"].append(dict(**info,signal=t,**{f:number(batch[f],f) for f in DAILY[:4]}))
        for security,qty in sorted(batch["positions"].items()):
            out["positions"].append(dict(**info,signal=t,security_id=sid(security),position=number(qty,"position")))
        for i,(security,x,y) in enumerate(batch["full_local_orders"]):
            out["local"].append(dict(**info,signal=t,ordinal=i,security_id=sid(security),
                                     field_2=number(x,"local2"),field_3=number(y,"local3")))
    for t,flag,orders in book["submitted"]:
        stamp(t)
        need(type(flag) is int,"packet")
        out["packets"].append(dict(**info,date=t,field_2=flag,lines=len(orders)))
        for i,(security,x,y) in enumerate(orders):
            out["orders"].append(dict(**info,date=t,ordinal=i,security_id=sid(security),
                                      field_2=number(x,"orders2"),field_3=number(y,"orders3")))
    for i,(t,security,x,y,z) in enumerate(book["fills"]):
        out["fills"].append(dict(**info,date=stamp(t),ordinal=i,security_id=sid(security),
                                 field_3=number(x,"fills3"),field_4=number(y,"fills4"),field_5=number(z,"fills5")))


def extract(destination):
    need(not destination.exists(),"new directory required")
    data = {k:[] for k in "books daily signals positions local packets orders fills".split()}
    for year in SOURCES:
        books = source(year)
        for model,branch in BOOKS.items():
            try:
                collect(year,model,books[branch],data)
            except Exception as exc:
                why = str(exc) if type(exc) is ValueError and re.fullmatch(r"[a-z0-9_/ ]+",str(exc)) else type(exc).__name__
                raise ValueError(f"STOP {year}/{model}/{why}") from None
    destination.mkdir()
    manifest = dict(base=BASE,schema=SCHEMA,books=BOOKS,sources=SOURCES,files={})
    for key,rows in data.items():
        dest = destination/(key+".csv")
        with dest.open("x", encoding="utf-8",newline="") as stream:
            writer = csv.DictWriter(stream,fieldnames=list(rows[0]),lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        manifest["files"][dest.name] = dict(rows=len(rows),sha256=sha256(dest.read_bytes()).hexdigest())
    (destination/"manifest.json").write_text(json.dumps(manifest,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print("MATCH", {k:len(v) for k,v in data.items()})


if __name__=="__main__":
    extract(Path(sys.argv[1]))
