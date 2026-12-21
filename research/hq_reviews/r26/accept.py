"""Стыки входов R25 и необходимое условие переноса акций по заданным правилам"""
import argparse
from collections import Counter, defaultdict
import csv
from fractions import Fraction as F
import hashlib
from pathlib import Path
import struct
import tempfile

HERE = Path(__file__).resolve().parent
R = HERE.parent/"r25"
ROOT = HERE.parents[2]
D = R/"results"
A,B,S,L,K = D/"terra_a",D/"terra_b/final",D/"sol_1/output",D/"sol_2/output",D/"astra"
FIRST,LAST = "2019-12-31","2020-12-30"
PAIR = ("signal","security_id")
KEY = ("signal","date","security_id")


def need(ok,*info):
    if not ok:
        raise ValueError(info)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        rows = list(csv.DictReader(src,strict=True))
    need(all(None not in row and None not in row.values() for row in rows),path)
    return rows


def write(path,rows):
    with path.open("x",encoding="utf-8",newline="") as dst:
        table = csv.DictWriter(dst,fieldnames=list(rows[0]),lineterminator="\n")
        table.writeheader()
        table.writerows(rows)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def index(rows,key,expected=None):
    data = {tuple(r[k] for k in key):r for r in rows}
    need(len(data)==len(rows),"duplicate",key)
    if expected is not None:
        need(data.keys()==set(expected),"coverage",key,sorted(set(expected)^data.keys())[:1])
    return data


def matrix_check(grid,signals):
    variants = [("history","HM"),("boosted_market","B")]
    matrix = index(read(K/"matrices.csv"),("signal","method","interp"),
                   [(s,m,i) for s in signals for m,_ in variants for i in ("once","separate")])
    f = index(read(K/"forecasts.csv"),("signal","method","security_id"),
              [(s,m,i) for (s,i),g in grid.items() if g["active"]=="1" for m,_ in variants])
    ranks = index(read(K/"intervals.csv"),("signal","scenario"),
                  [(s,str(j)) for s in signals for j in range(1,61)])
    for s in signals:
        ids = [r["security_id"] for r in sorted((g for (t,_),g in grid.items()
               if t==s and g["active"]=="1"),key=lambda g:int(g["ordinal"]))]
        need(len(ids)==16,s)
        for j in range(1,61):
            row = ranks[s,str(j)]
            need(row["origin"]<row["entry"]<row["exit"]<s and row["weight"]=="1/60",s,j)
        for method,books in variants:
            for j,i in enumerate(ids,1):
                q = f[s,method,i]
                need(q["books"]==books and int(q["ordinal"])==j and q["last_train_exit"]<s
                     and q["training_end"]<s and q["status"]=="PASS",s,i)
            for rule in ("once","separate"):
                r = matrix[s,method,rule]
                path = K/r["file"]
                need(r["books"]==books and r["status"]=="PASS" and sha(path)==r["file_sha256"],path)
                data = read(path)
                need(len(data)==60 and list(data[0])==ids,path)
                raw = struct.pack("<960d",*(float(row[i]) for row in data for i in ids))
                need(hashlib.sha256(raw).hexdigest()==r["matrix_sha256"],path)


def carry(possible,active,mark,quote):
    # Верхняя граница присутствия акции. Количества, касса и заявки не моделируются
    if active:
        return True,"ACTIVE",""
    if not possible:
        return False,"NO_POSITION",""
    if mark["admission"]!="CONDITIONAL" or quote["admissible"]!="OK":
        return True,"UNKNOWN",""
    limit = -(-95*F(mark["mark_usd"])//1)
    if F(quote["admissible_close_usd"])*100>=limit:
        return False,"FULL_EXIT",limit
    return True,"LIMIT_MISS",limit


def join(out):
    for pin in read(R/"inputs/kit.csv"):
        need(sha(R/"inputs"/pin["file"])==pin["sha256"],pin)
    for pin in read(HERE/"inputs/kit.csv"):
        need(sha(ROOT/pin["path"])==pin["sha256"],pin)
    controls = ((A,"pilot_checks",64,"OK"),(A,"r21_checks",358,"OK"),
                (B,"r21_check",5,"MATCH"),(B,"short_linkage",30,"MATCH"),
                (L,"pilot_checks",69,"PASS"),(L,"pilot_state",6,"PASS"),
                (K,"balances",6,"PASS"),(K,"checks",12,"PASS"))
    for folder,name,total,status in controls:
        rows = read(folder/(name+".csv"))
        need(len(rows)==total and all(r["status"]==status for r in rows),folder,name)
    win = {r["signal"]:r for r in read(R/"inputs/windows.csv")}
    grid = index(read(R/"inputs/universe.csv"),PAIR)
    days = defaultdict(list)
    for r in read(R/"inputs/sessions.csv"):
        days[r["signal"]].append(r["date"])
    daily = {(s,d,i) for s,i in grid for d in days[s]}
    need(len(win)==12 and len(grid)==490 and len(daily)==10319,"grid")
    matrix_check(grid,win)
    marks = index(read(S/"marks.csv"),PAIR,grid)
    quotes = index(read(A/"closes.csv"),KEY,daily)
    opens = index(read(A/"execution.csv"),PAIR,grid)
    actions = index(read(B/"events.csv"),KEY)
    need(actions.keys()<=daily,"off-grid actions")
    cover = index(read(B/"coverage.csv"),KEY,daily)
    reports = index(read(L/"coverage.csv"),PAIR,grid)
    links = index(read(L/"links.csv"),PAIR,[k for k in grid if win[k[0]]["end"]!=LAST])
    settlements = index(read(B/"settlements.csv"),("sale_date",),[(d,) for dates in days.values() for d in dates])
    need([d for (d,),r in sorted(settlements.items()) if r["settlement_t_plus_2"]=="UNKNOWN"]==
         ["2020-12-29","2020-12-30"],"T+2")
    need(settlements[("2020-10-07",)]["settlement_t_plus_2"]=="2020-10-09" and
         settlements[("2020-10-08",)]["settlement_t_plus_2"]=="2020-10-13","T record boundary")
    possible,trace,gaps,monthly = set(),[],[],[]
    for s,w in sorted(win.items()):
        stats = Counter()
        for pair in sorted(k for k in grid if k[0]==s):
            i = pair[1]
            m,a,x = marks[pair],opens[pair],reports[pair]
            active = grid[pair]["active"]
            need(m["active"]==x["active"]==active and a==quotes[s,w["execution"],i],pair,"execution")
            need(m["next_session"]==x["execution"]==w["execution"] and x["end"]==w["end"],pair)
            start = m["admission"]=="CONDITIONAL"
            need(x["start_mark_status"]==("PASS" if start else "UNKNOWN"),pair,"mark")
            if pair in links:
                b = links[pair]
                end = w["end"]
                close = quotes[s,end,i]
                after = marks[end,i]
                ok = close["admissible"]=="OK" and after["admission"]=="CONDITIONAL"
                need(b["end"]==b["next_signal"]==end and x["link_status"]==b["status"]==
                     ("PASS" if ok else "UNKNOWN"),pair,"link")
                if ok:
                    need(F(close["admissible_close_usd"])==F(after["mark_usd"])==
                         F(b["old_close_usd"])==F(b["new_mark_usd"]),pair,"price")
            before = i in possible
            post,rule,limit = carry(before,active=="1",m,a)
            if post:
                possible.add(i)
            else:
                possible.discard(i)
            trace.append(dict(signal=s,security_id=i,symbol=m["source_symbol"],active=active,
                              possible_before=int(before),first_close_date=a["date"],mark=m["mark_usd"],
                              sale_limit_cents=limit,first_close=a["admissible_close_usd"],rule=rule,
                              possible_after=int(post),mark_needed=int(before or active=="1")))
            stats["missing_marks"]+=not start
            stats["active"]+=int(active)
            stats["missing_first"]+=a["admissible"]!="OK"
            unknown = 0
            for day in days[s]:
                key = s,day,i
                q,event = quotes[key],actions.get(key)
                need(int(cover[key]["event_rows"])==int(event is not None),key,"action")
                if event:
                    need(m["source_symbol"]==event["source_symbol"],key,"symbol")
                    stats["events"]+=1
                blocked = event is not None and event["usability"]=="STOP"
                need(blocked==(q["cash_failure"]=="true" or q["basis_failure"]=="true"),key,"flag")
                if q["admissible"]=="OK":
                    continue
                need(q["admissible"]=="UNKNOWN" and not q["admissible_close_usd"],key,"quote")
                unknown+=1
                on_execution = day==w["execution"]
                rights = before if on_execution else post
                needed = post or (on_execution and before)
                stats["events_blocked"]+=blocked
                stats["possible_dependency"]+=needed or (blocked and rights)
                gaps.append(dict(signal=s,date=day,security_id=i,symbol=m["source_symbol"],active=active,
                          reason=q["reason"],event_status=event["usability"] if event else "NO_SOURCE_ROW",
                          position_at_close_possible=int(post),price_needed_possible=int(needed),
                          action_needed_possible=int(blocked and rights)))
            need(unknown==int(x["unknown_closes"]) and int(x["stopped_closes"])==0 and
                 unknown+int(x["usable_closes"])==len(days[s])==int(x["expected_closes"]),pair,"coverage")
            stats["missing_closes"]+=unknown
        monthly.append(dict(signal=s,execution=w["execution"],end=w["end"],pairs=w["known"],
                expected_closes=w["daily_keys"],**{k:stats[k] for k in ("active","missing_marks",
                "missing_first","missing_closes","events","events_blocked","possible_dependency")}))
    need(len(actions)==152 and len(gaps)==43 and sum(r["events_blocked"] for r in monthly)==14,"sources")
    write(out/"windows.csv",monthly)
    write(out/"carry.csv",trace)
    write(out/"gaps.csv",sorted(gaps,key=lambda r:(r["date"],r["security_id"])))
    print("MATCH 490 marks, 435 links, 10319 closes, 152 events, 252 settlement keys, 48 matrices")
    print("GAPS",len(gaps),"possible dependencies",sum(r["possible_dependency"] for r in monthly))


if __name__=="__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out",type=Path)
    args = cli.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        target = args.out or Path(tmp)/"join"
        target.mkdir()
        join(target)
        if not args.out:
            for file in target.iterdir():
                need(sha(file)==sha(HERE/"inputs"/file.name),file.name)
