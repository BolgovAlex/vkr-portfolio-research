"""Сверка R44 на искусственных ценах без чтения рыночных наблюдений"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0,str(ROOT))

from research.hq_reviews.r40.joint import MODELS, check, index, read, save

SID = "security_id"
CASES = ("MARK","TOUCH","NONE","BUY_ONLY","SELL_ONLY")
METRICS = ("H","B","M","B-H","B-M","H-M")
PRIOR = HQ/"r44"
SCOPE = "SYNTHETIC_ONLY"
FEE = D("0.0003")
VERSIONS = ("signal","account_sha256","queue_sha256","targets_sha256")


def source(role,table):
    rows = read(PRIOR/f"results/{role}/output/{table}.csv")
    check(all(r["scope"]==SCOPE for r in rows),role,table,"scope")
    return rows


def filled(n,price,limit):
    return n if (n>0 and price<=limit) or (n<0 and price>=limit) else 0


def positions(out,tickets,quotes,initial):
    prices = index(read(PRIOR/"inputs/synthetic.csv"),"case",SID)
    check(len(tickets)==59 and len(quotes)==19 and len(prices)==95 and
          all(r["scope"]==SCOPE for r in prices.values()),"test roster")
    pre = index(read(PRIOR/"inputs/preflight.csv"),"model")
    fills = index(source("sol_4","fills"),"case","model",SID)
    summary = index(source("sol_4","summary"),"case","model")
    pos = index(source("sol_1","positions"),"case","model",SID)
    exits = index(source("sol_1","failed_exits"),"case","model",SID)
    slacks = index(source("sol_1","limits"),"case","model")
    check(len(pos)==295 and len(fills)==205 and len(slacks)==len(summary)==15,"coverage")
    data = []
    for case in CASES:
        for m in MODELS:
            num = blocked = failed = 0
            values = {}
            buys = sales = delta = fees = D(0)
            for (book,sid),t in tickets.items():
                if book!=m:
                    continue
                key = case,m,sid
                row = pos[key]
                held,n = int(t["held"]),int(t["change"])
                change = 0
                price = None
                if held or n:
                    price = int(prices[case,sid]["close_cents"])
                    check(price>0 and D(t["mark_usd"])*100==int(quotes[sid,]["mark_cents"]),key)
                    delta += held*(D(price)/100-D(t["mark_usd"]))
                if n:
                    term = quotes[sid,]
                    check(term["trade_side"]==("BUY" if n>0 else "SELL"),key)
                    change = filled(n,price,int(term["limit_cents"]))
                    r = fills.pop(key)
                    gross = D(abs(change)*price)/100
                    fee = gross*FEE
                    check(all(r[k]==pre[m,][k]==t[k] for k in VERSIONS) and
                          int(r["close_cents"])==price and int(r["filled_signed"])==change and
                          D(r["gross_usd"])==gross and D(r["fee_usd"])==fee,key,"cash flow")
                    num += change!=0
                    blocked += change==0
                    fees += fee
                    if change>0:
                        buys += gross
                    else:
                        sales += gross
                after = held+change
                value = D(after*price)/100 if after else D(0)
                check(after>=0 and int(row["held"])==held and int(row["filled_signed"])==change and
                      int(row["after"])==after and D(row["value_usd"])==value,key,"position")
                if t["active"]=="False" and after:
                    check(exits.pop(key)==row,key,"failed exit")
                    failed += 1
                values[sid] = value
            a = summary[case,m]
            check(num==int(a["fill_count"]) and blocked==int(a["refusal_count"]) and
                  D(a["fee_usd"])==fees and D(a["buy_gross_usd"])==buys and
                  D(a["sell_gross_usd"])==sales,case,m,"turnover")
            nav = initial[m]+delta-fees
            equity = sum(values.values())
            margin80 = D(".8")*nav-equity
            margin10 = D(".1")*nav-max(values.values())
            tight = "|".join(sorted(sid for sid,x in values.items() if x==max(values.values())))
            b = slacks[case,m]
            check(D(b["nav_usd"])==nav and D(b["equity_usd"])==equity and
                  D(b["slack80_usd"])==margin80 and D(b["slack10_usd"])==margin10 and
                  b["tightest"]==tight,case,m,"margin")
            check(buys*(1+FEE)<=D(pre[m,]["reserve_usd"]) and D(pre[m,]["unused_usd"])>=0,case,m)
            data.append(dict(case=case,model=m,passed=num,rejected=blocked,failed_exits=failed,
                             buy_debit_usd=buys*(1+FEE),sales_due_usd=sales*(1-FEE),
                             fees_usd=fees,repricing_usd=delta,equity_usd=equity,nav_usd=nav,
                             slack80_usd=margin80,slack10_usd=margin10,tightest=tight,scope=SCOPE))
    check(not exits and not fills,"extra keys")
    save(out/"portfolios.csv",data)
    return index(data,"case","model")


def value(metric,amounts):
    a,_,b = metric.partition("-")
    return amounts[a]-amounts[b] if b else amounts[a]


def ranges(out,tickets,quotes,initial,books):
    certificates = index(source("astra","bounds"),"metric")
    witnesses = index(source("astra","witnesses"),"metric","edge",SID)
    check(len(certificates)==6 and len(witnesses)==228,"proof count")
    vectors = defaultdict(dict)
    for (sid,),term in quotes.items():
        mark,limit = (int(term[k]) for k in ("mark_cents","limit_cents"))
        outside = limit+(1 if term["trade_side"]=="BUY" else -1)
        low,high = sorted((mark,outside))
        for cents in range(low,high+1):
            delta = {}
            for m in MODELS:
                t = tickets.get((m,sid))
                if not t:
                    delta[m] = D(0)
                    continue
                k = filled(int(t["change"]),cents,limit)
                delta[m] = (D(int(t["held"])*(cents-mark))-abs(k)*cents*FEE)/100
            vectors[sid][cents] = delta
    data = []
    for metric in METRICS:
        base = value(metric,initial)
        r = certificates[metric,]
        limits = {}
        for edge,field,fn in [("MIN","minimum_usd",min),("MAX","maximum_usd",max)]:
            target = base
            for sid,table in vectors.items():
                price = int(witnesses.pop((metric,edge,sid))["close_cents"])
                best = fn(value(metric,v) for v in table.values())
                check(value(metric,table[price])==best,metric,edge,sid,"witness")
                target += best
            check(target==D(r[field]),metric,edge,"range")
            limits[edge] = target
        vals = [value(metric,{m:books[case,m]["nav_usd"] for m in MODELS}) for case in CASES]
        check(limits["MIN"]<=min(vals)<=max(vals)<=limits["MAX"],metric,"test cases")
        data.append(dict(metric=metric,before_usd=base,minimum_usd=limits["MIN"],maximum_usd=limits["MAX"],
                         five_min_usd=min(vals),five_max_usd=max(vals),scope=SCOPE))
    check(not witnesses,"extra witnesses")
    save(out/"bounds.csv",data)


def arithmetic(out):
    initial = {r["model"]:D(r["nav_usd"]) for r in read(HQ/"r34/inputs/next.csv")}
    quotes = index(read(PRIOR/"inputs/conditions.csv"),SID)
    tickets = index(read(HQ/"r43/inputs/tickets.csv"),"model",SID)
    books = positions(out,tickets,quotes,initial)
    ranges(out,tickets,quotes,initial,books)
    return books


def ledger(out,books):
    from research.hq_reviews.r44.results.sol_2.run import reconcile
    fills = source("sol_4","fills")
    moves = source("sol_3","transfers")
    original = deepcopy((fills,moves))
    prior = index(read(HQ/"r42/results/sol_2/output/balances.csv"),"model","mode")
    fe = index([r for r in read(HQ/"r42/results/sol_3/output/queue.csv") if r[SID]=="CUSIP.337932107"],
               "model","mode")
    keys = index(read(PRIOR/"inputs/preflight.csv"),"model")
    transfers = index(moves,"model","mode")
    check(len(transfers)==len(prior)==len(fe)==9,"FE")
    for key,r in transfers.items():
        m,mode = key
        old = fe[key]
        check(all(r[k]==keys[m,][k] for k in VERSIONS) and
              all(r[k]==old[k] for k in (SID,"origin","action")) and D(r["amount_usd"])==D(old["amount_usd"]),key)
        for k in ("credit_close_usd","available_today_usd","available_next_usd","rights_after_usd"):
            value = prior[key][k] if k=="rights_after_usd" else old[k]
            check(r[k]==value=="UNKNOWN" if mode=="STRICT" else D(r[k])==D(value),key,k)
    result = index(reconcile(ROOT,fills,moves),"model","mode","case")
    check(len(result)==33 and result==index(source("sol_2","ledger"),"model","mode","case") and
          (fills,moves)==original,"combined result")
    columns = ("cash_close_usd","unsettled_usd","rights_usd","equity_usd","fees_usd","nav_usd")
    data = []
    for m in MODELS:
        for mode in ("STRICT","KEEP","PLAN_CLOSE"):
            for case in (("NOT_RUN",) if mode=="STRICT" else CASES):
                r = result[m,mode,case]
                check(all(r[k]==keys[m,][k] for k in VERSIONS) and r["submission"]=="STOP",m,mode,case)
                if mode=="STRICT":
                    check(r["status"]=="STOP" and all(r[k]=="UNKNOWN" for k in columns),m,"stop")
                else:
                    book = books[case,m]
                    after = prior[m,mode]
                    cash = D(after["cash_after_close_usd"])-book["buy_debit_usd"]
                    sales = book["sales_due_usd"]
                    rights = D(after["rights_after_usd"])
                    nav = cash+sales+rights+book["equity_usd"]
                    check(r["status"]=="CONDITIONAL" and nav==book["nav_usd"] and
                          tuple(D(r[k]) for k in columns)==(cash,sales,rights,book["equity_usd"],book["fees_usd"],nav),
                          m,mode,case,"postings")
                data.append({k:r[k] for k in ("model","mode","case","status",*columns,"submission","scope")})
    for defect in ("duplicate","missing","wrong_fee","wrong_close","wrong_account","zero_FE"):
        a,b = deepcopy(original)
        if defect=="duplicate":
            a.append(a[-1].copy())
        elif defect=="missing":
            a = [r for r in a if r[SID]!=a[0][SID]]
        elif defect=="wrong_fee":
            a[-1]["fee_usd"]="99999"
        elif defect=="wrong_close":
            a[-1]["close_cents"]="0"
        elif defect=="wrong_account":
            b[-1]["account_sha256"]="0"*64
        else:
            next(r for r in b if r["model"]=="B" and r["mode"]=="PLAN_CLOSE")["amount_usd"]="1"
        before = deepcopy((a,b))
        try:
            reconcile(ROOT,a,b)
        except ValueError:
            check((a,b)==before,defect,"partial write")
        else:
            raise ValueError(("corrupt package accepted",defect))
    check((fills,moves)==original,"mutated")
    save(out/"ledger.csv",data)


def request(out):
    """Паспорт подготовки, который не дает права читать новую цену"""
    from hashlib import sha256
    import json
    manifest = json.loads((HERE/"inputs.json").read_text())
    kit = {r["path"]:r["sha256"] for r in read(HERE/"inputs/kit.csv")}
    paths = ["r44/inputs/preflight.csv","r43/inputs/tickets.csv",
             "r43/results/sol_4/output/prices.csv","r44/inputs/conditions.csv",
             *(f"r34/inputs/{m}.account.json" for m in MODELS),
             "r43/results/sol_3/output/rights.csv","r44/results/sol_3/output/transfers.csv",
             "r34/results/terra_b/output/prior.csv","r43/results/sol_1/output/bounds.csv"]
    pinned = {}
    for name in paths:
        path = HQ/name
        key = path.relative_to(ROOT).as_posix()
        check(sha256(path.read_bytes()).hexdigest()==kit[key],key)
        pinned[key] = kit[key]
    tests = {name:sha256((out/name).read_bytes()).hexdigest()
             for name in ("portfolios.csv","ledger.csv","bounds.csv")}
    spec = dict(scope="PREPARATION_ONLY",signal="2020-02-28",boundary="2020-03-02",
                market="US",assembly=manifest["assembly"],models=list(MODELS),
                policy="STRICT",event_coverage="UNKNOWN",authorization="NOT_GRANTED",
                transition="STOP",submission="STOP",price_reads=0,
                allowed_new_observations=0,allowed_optimizations=0,allowed_trades=0,
                annual_slots_granted=0,inputs=pinned,synthetic_only=tests)
    (out/"request.json").write_text(json.dumps(spec,sort_keys=True,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    folder = Path(sys.argv[1]).resolve()
    folder.mkdir()
    books = arithmetic(folder)
    ledger(folder,books)
    request(folder)
    print("MATCH 205 synthetic terms, 295 positions, 15 portfolios, 12 bounds, 228 witness prices")
    print("MATCH 9 FE transfers, 3 strict stops, 30 conditional accounts, 6 rejected packets")
