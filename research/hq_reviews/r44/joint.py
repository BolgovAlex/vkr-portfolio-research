"""Совместная приемка R43 на сигнале 28.02.2020 и тестовые цены без новых наблюдений"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal as D
from fractions import Fraction as F
from hashlib import sha256
from itertools import combinations, permutations, product
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r40.joint import MODELS, check, index, read, save
from research.hq_reviews.r43.results.sol_2.run import preflight

PRIOR = HQ/"r43"
SID = "security_id"
CASH = "cash_before_usd"
SIGNAL = "2020-02-28"


def source(role, table):
    return read(PRIOR/f"results/{role}/output/{table}.csv")


def admission(out):
    files = [source("sol_1","funds"),source("sol_3","rights"),source("sol_4","prices")]
    before = deepcopy(files)
    result = preflight(ROOT,*files)
    got = index(result,"model")
    check(got==index(source("sol_2","preflight"),"model") and files==before,"preflight")
    for group,field,value in [(1,None,None),(0,"account_sha256","0"*64),(0,"reserve_usd","0"),
                              (1,"action","PRESERVE"),(2,"limit_usd","0.01")]:
        probe = deepcopy(files)
        if group==1:
            line = next(r for r in probe[1] if r["model"]=="B" and r["action"]=="STOP")
            check(D(line["amount_usd"])==0,"FE B")
        else:
            line = probe[group][-1]
        if field is None:
            probe[group].remove(line)
        else:
            check(line[field]!=value,"test set")
            line[field] = value
        initial = deepcopy(probe)
        try:
            preflight(ROOT,*probe)
        except ValueError:
            check(probe==initial,"partial write",group,field)
        else:
            raise ValueError(("bad input accepted",group,field))
    check(result==preflight(ROOT,*files) and files==before,"repeat")
    rights = index(files[1],"model",SID,"origin")
    evidence = index(source("sol_3","evidence"),"model",SID,"origin")
    check(len(rights)==18 and rights.keys()==evidence.keys(),"rights")
    for m in MODELS:
        bal = got[m,]
        check(bal["transition"]==bal["submission"]=="STOP" and int(bal["price_reads"])==0 and
              int(bal["open_rights"])==6 and int(bal["blocking_rights"])==1,m,"strict")
        raw = (HQ/f"r34/inputs/{m}.account.json").read_bytes()
        check(sha256(raw).hexdigest()==bal["account_sha256"],m,"account")
        state = json.loads(raw)
        pos = dict(state["positions"])
        open_rights = index(state["rights"],SID,"origin")
        check(len(open_rights)==6,m)
        for (sid,origin),claim in open_rights.items():
            r,e = rights[m,sid,origin],evidence[m,sid,origin]
            blocked = sid=="CUSIP.337932107" and origin=="2020-02-06"
            check(F(r["amount_usd"])==F(claim["amount"])==F(e["amount_usd"]) and
                  r["planned_date"]==claim["planned"] and int(e["quantity_at_signal"])==pos.get(sid,0)
                  and r["actual_credit"]==r["actual_available"]=="UNKNOWN" and
                  r["action"]==("STOP" if blocked else "PRESERVE") and
                  e["blocks_next_transition"]==("YES" if blocked else "NO"),m,sid,origin)
    save(out/"preflight.csv",result)
    return index(files[0],"model"),index(files[2],"model",SID)


def reserve(out,funds,tickets):
    bounds = index(source("sol_1","bounds"),"model")
    changes = index(source("sol_1","witness"),"model",SID)
    report = []
    for m in MODELS:
        f,b = funds[m,],bounds[m,]
        cash = F(f[CASH])
        buys = {}
        for (book,sid),t in tickets.items():
            if book!=m:
                continue
            q = int(t["target"])-int(t["held"])
            change = int(t["change"])
            if q<=0:
                check(change==q,m,sid,"held or sold")
                continue
            unit = int(F(t["mark_usd"])*105)*F(10003,1000000)
            buys[sid] = (q,change,unit)
        full = sum(q*unit for q,_,unit in buys.values())
        held = sum(n*unit for _,n,unit in buys.values())
        check(full==F(b["full_reserve_usd"])>cash and held==F(f["reserve_usd"]) and
              cash-held==F(f["unused_usd"])>=0,m,"cash")
        low = max(full*n/q for q,n,_ in buys.values())
        high = min(full*(n+1)/q for q,n,_ in buys.values())
        check(low<=cash<high<=full and b["lower_included"]=="YES" and b["upper_included"]=="NO",m)
        for name,value in (("lower",low),("upper",high)):
            check(value==F(int(b[name+"_usd_num"]),int(b[name+"_usd_den"])),name)
        micro = F(1,10**6)
        down,up = (cash-low)//micro+1,-((cash-high)//micro)
        check(down==int(b["first_decrease_micro_usd"]) and up==int(b["first_increase_micro_usd"]),m)
        changed = [[],[]]
        for sid,(q,n,unit) in buys.items():
            w = changes[m,sid]
            get = lambda step: (cash+step*micro)*q//full
            check(get(0)==get(1-down)==get(up-1)==n and
                  get(-down)==int(w["shares_at_first_decrease"]) and
                  get(up)==int(w["shares_at_first_increase"]) and F(w["unit_with_fee_usd"])==unit,m,sid)
            for i,step in enumerate((-down,up)):
                if get(step)!=n:
                    changed[i].append(sid)
        check(all(changed),m,"endpoints")
        report.append(dict(model=m,cash_usd=f[CASH],reserve_usd=f["reserve_usd"],unused_usd=f["unused_usd"],
                           first_decrease_usd=D(down)/10**6,lower_ids="|".join(sorted(changed[0])),
                           first_increase_usd=D(up)/10**6,upper_ids="|".join(sorted(changed[1]))))
    save(out/"cash.csv",report)


def synthetic(out,tickets,prices):
    # Один и тот же искусственный курс для всех зависимых книг
    required = index(source("sol_4","quote_requirements"),SID)
    needs,levels = defaultdict(set),defaultdict(set)
    check(len(tickets)==59 and len(prices)==41,"tickets")
    for (m,sid),row in tickets.items():
        n = int(row["change"])
        if int(row["held"]) or n:
            needs[sid].add(m)
        if not n:
            check((m,sid) not in prices,m,sid)
            continue
        p = prices[m,sid]
        side = "BUY" if n>0 else "SELL"
        mark = D(row["mark_usd"])*100
        limit = (int(mark)*105//100 if n>0 else (int(mark)*95+99)//100)
        check(mark==int(mark)>0 and p["trade_side"]==side and int(p["quantity"])==abs(n) and
              limit==D(p["limit_usd"])*100 and mark==D(p["mark_usd"])*100,m,sid)
        levels[sid].add((side,int(mark),limit))
    check(len(required)==19 and {k for k, in required}==levels.keys()==needs.keys(),"price coverage")
    tests,requests = [],[]
    for sid,values in sorted(levels.items()):
        (side,mark,limit), = values
        q = required[sid,]
        field = "max_price_cents" if side=="BUY" else "min_price_cents"
        active = {m for m in MODELS if (m,sid) in prices}
        check(set(q["dependent_books"].split("|"))==active and int(q[field])==limit and
              q["next_price_cents"]==q["price_check"]=="UNKNOWN",sid,"limit")
        requests.append(dict(security_id=sid,trade_side=side,mark_cents=mark,limit_cents=limit,
                             order_books="|".join(sorted(active)),valuation_or_order_books="|".join(sorted(needs[sid])),
                             price_reads=0,submission="STOP"))
        outside = limit+(1 if side=="BUY" else -1)
        for tag,cents in (("MARK",mark),("TOUCH",limit),("NONE",outside),
                          ("BUY_ONLY",limit if side=="BUY" else outside),
                          ("SELL_ONLY",limit if side=="SELL" else outside)):
            check(cents>0,sid)
            tests.append(dict(case=tag,security_id=sid,close_cents=cents,scope="SYNTHETIC_ONLY"))
    save(out/"conditions.csv",requests)
    save(out/"synthetic.csv",tests)


def rankings(out):
    def astra(table):
        return source("astra",table)
    def positive(row):
        return row["sign"]=="POS" and 0<D(row["product_gap_min"])<=D(row["product_gap_max"])
    grid = index(read(HQ/"r42/inputs/common.csv"),SID,"trade_side","depth_shares")
    issues = {(sid,side) for sid,side,d in grid}
    check(len(issues)==19,"issues")
    budgets = index(read(HQ/"r40/inputs/combined.csv"),"model")
    thresholds = index(read(HQ/"r42/inputs/signs.csv"),"interpolation","forecast","pair")
    proofs = index(astra("orders"),"interpolation","forecast","ranking")
    keys = set(product(("once","separate"),("H","B"),map("".join,permutations(MODELS))))
    check(set(proofs)==keys,"permutations")
    witness = index(astra("witnesses"),"proof_id",SID,"trade_side")
    balances = index(astra("balances"),"proof_id","model")
    signs = index(astra("signs"),"proof_id","higher","lower")
    exclusions = index(astra("exclusions"),"proof_id")
    report = []
    for (method,pred,order),r in sorted(proofs.items()):
        pid = r["proof_id"]
        check(pid=="_".join((method,pred,order)),pid)
        amounts = {m:"" for m in MODELS}
        moved = ""
        if r["status"]=="YES":
            amounts = dict.fromkeys(MODELS,D(0))
            moved = 0
            for sid,side in issues:
                w = witness.pop((pid,sid,side))
                d = int(w["depth_shares"])
                z = grid[sid,side,str(d)]
                full = max(int(z[m+"_shares"]) for m in MODELS)
                check(int(w["full_depth"])==full and 0<=d<=full,pid,sid)
                moved += d<full
                for m in MODELS:
                    x = max(int(z[m+"_shares"])-d,0)*D(z["unit_loss_usd"])
                    check(x==D(z[m+"_loss_usd"]),pid,sid,m)
                    amounts[m] += x
            for m,loss in amounts.items():
                b = budgets[m,]
                left = D(b["loss_cap_usd"])-loss
                v = balances.pop((pid,m))
                check(D(v["loss_usd"])==loss and D(v["cap_usd"])==D(b["loss_cap_usd"]) and
                      D(v["spare_usd"])==left>=0 and
                      D(v["slack80_usd"])==D(b["floor80_usd"])+D(".8")*left>=0 and
                      D(v["slack10_usd"])==D(b["floor10_usd"])+D(".1")*left>=0,pid,m)
            for a,b in combinations(order,2):
                check(positive(signs.pop((pid,a,b))),pid,a,b)
        elif r["status"]=="NO":
            e = exclusions.pop((pid,))
            a,b = e["higher"],e["lower"]
            t = thresholds[method,pred,a+"-"+b]
            check(order.index(a)>order.index(b) and positive(e) and D(e["lower_loss_usd"])==0 and
                  D(e["higher_loss_usd"])==D(budgets[a,]["loss_cap_usd"])==D(t["cap_usd"])<
                  D(t["lower_usd"])==D(e["r41_lower_usd"]) and e["r41_sign_cap"]==t["sign_cap"]=="POS",
                  pid,"exclusion")
        else:
            check(r["status"]=="UNKNOWN",pid)
        report.append(dict(**r,changed_issues=moved,loss_H=amounts["H"],loss_B=amounts["B"],
                           loss_M=amounts["M"],actual_order="UNKNOWN"))
    check(not (witness or balances or signs or exclusions),"extra proof rows")
    save(out/"rankings.csv",report)


if __name__=="__main__":
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir()
    funds,prices = admission(folder)
    tickets = index(read(PRIOR/"inputs/tickets.csv"),"model",SID)
    reserve(folder,funds,tickets)
    synthetic(folder,tickets,prices)
    rankings(folder)
    print("MATCH 3 accounts, 59 tickets, 41 terms, 18 rights, 5 rejected packets, 0 future reads")
    print("MATCH 24 rankings, 19 issues, 95 synthetic quotes for R44")
