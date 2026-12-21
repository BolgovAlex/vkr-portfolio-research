"""Независимая точная сверка R24 Astra, без импорта основного расчета"""
from collections import defaultdict, Counter
from fractions import Fraction as F
import csv
import hashlib
from itertools import accumulate, product
import json
from pathlib import Path
import shutil
import sys
import tempfile

RATE = F(3, 10_000)
BOOKS = "HBM"
DATES = {"2019-12-31": "2020-01-02", "2020-01-31": "2020-02-03"}
PAIRS = ("B-H", "H-M", "B-M")
RADII = ("0", "1", "10", "100", "LIMIT")
MODES = ("FULL_CAP", "FREE_CAP")
SIDES = {"BUY": 1, "SELL": -1}
BASE = "signal execution pair radius mode"
POOL = "security_id side"


def check(ok, *message):
    if not ok:
        raise ValueError(message)


def table(folder, name, key):
    rows = {}
    path = folder / (name + ".csv")
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream, strict=True)
        for row in r:
            k = tuple(row[i] for i in key.split())
            check(k not in rows and None not in row and None not in row.values(), name, k)
            rows[k] = row
    return rows


def equal(row, expected, key, label):
    for k, v in expected.items():
        check(row[k] == str(v), label, key, k)


def terms(group, radius):
    C, L, d, quantities = group
    spread = d*(L-C)
    return C, d, spread if radius == "LIMIT" else min(spread, C*F(radius)/10_000)


def common_local(group, radius, mode, x, y, nx, ny):
    # Накопленные коэффициенты каждой акции в разности, начиная с нулевого префикса
    c, d, u = terms(group, radius)
    qty = group[3]
    n = max(qty.values())
    wx, wy = 10_000/nx, 10_000/ny
    sx, sy = qty.get(x, 0), qty.get(y, 0)
    prefix = list(accumulate((wy*int(j <= sy)-wx*int(j <= sx) for j in range(1, n+1)), initial=F(0)))
    cap_price = u*(1 + d*RATE)
    min_prefix = max_prefix = (F(0), 0)
    lows, highs = [], []
    for k, total in enumerate(prefix):
        if total < min_prefix[0]:
            min_prefix = total, k
        if total > max_prefix[0]:
            max_prefix = total, k
        if k != n and mode == "FULL_CAP":
            continue
        base = total * c * RATE
        lows.append((base + cap_price*(total-max_prefix[0]), k, max_prefix[1] if u else 0))
        highs.append((base + cap_price*(total-min_prefix[0]), k, min_prefix[1] if u else 0))
    return min(lows), min(highs, key=lambda a: (-a[0], a[1], a[2]))


def separate_local(group, radius, mode, x, y, nx, ny):
    c, d, u = terms(group, radius)
    sx, sy = (group[3].get(b, 0) for b in (x, y))
    cheap = (RATE*c) if mode == "FULL_CAP" else F(0)
    dear = RATE*(c+d*u)+u
    return 10_000*(sy*cheap/ny-sx*dear/nx), 10_000*(sy*dear/ny-sx*cheap/nx)


def read_inputs(root):
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    check(digest(root/"kit.csv") == "0306f01a57011bef0c5111a5a321121431305c6810d5bae391127f30a6188d2a", "kit")
    kit = table(root, "kit", "file")
    for (name,), r in kit.items():
        check(digest(root/name) == r["sha256"], name)
    accounts = table(root, "accounts", "signal model")
    positions = table(root, "positions", "signal model security_id")
    orders = table(root, "orders", "signal model security_id")
    check((len(orders), len(positions), len(accounts)) == (67, 106, 6), "inputs")
    dates = {}
    for day, date in DATES.items():
        a = {m: accounts[day, m] for m in BOOKS}
        p = {m: {s:(int(v["held"]), F(v["close_usd"])) for (e,b,s),v in positions.items()
                 if (e,b)==(day,m) and v["execution"] == date} for m in BOOKS}
        g = {}
        for (e, m, sid), r in orders.items():
            if e != day:
                continue
            side = r["side"]
            c, l, d = F(r["close_usd"]), F(r["limit_usd"]), SIDES[side]
            q, held = int(r["qty"]), int(r["held"])
            check(r["execution"] == date and p[m][sid] == (held,c) and min(c,l)>0
                  and d*(l-c)>=0 and q>0 and held+d*q>=0, day,m,sid)
            group = g.setdefault((sid,side), (c,l,d,{}))
            check(group[:3] == (c,l,d) and m not in group[-1], "common terms", day,sid,side,m)
            group[-1][m] = q
            check(q*c*RATE == F(r["archive_fee_usd"]), "archive fee", day,m,sid)
        for m in BOOKS:
            check(a[m]["execution"] == date and sum(m in v[-1] for v in g.values()) == int(a[m]["orders"]),
                  "archive count",day,m)
        dates[day] = a,p,g
    check(sum(len(v[2]) for v in dates.values()) == 32, "pools")
    return dates


def simulate(a, p, groups, rows):
    ledger, fills = {}, {}
    for m in BOOKS:
        held = {s:n for s,(n,c) in p[m].items()}
        settled = F(a[m]["signal_cash_usd"])
        spent = sale = fee = walk = F(0)
        for (sid,side), group in groups.items():
            c,l,d,qty = group
            Q = qty.get(m, 0)
            prefix = rows[sid,side][:Q]
            q = len(prefix)
            gross = sum(prefix,F(0))
            charge, impact = gross*RATE, sum((abs(v-c) for v in prefix),F(0))
            fills[sid,side,m] = dict(qty=Q, filled=q, walk_usd=impact, gross_usd=gross, fee_usd=charge)
            if Q:
                held[sid] += d*q
                check(held[sid]>=0 and (not prefix or d*(prefix[-1]-l)<=0), sid, side, m)
            fee += charge
            walk += impact
            if d==1:
                spent += gross+charge
            else:
                sale += gross-charge
        check(spent <= F(a[m]["reserved_usd"]) <= settled, "reserve", m)
        cash = settled - spent + F(a[m]["payment_after_trades_usd"])
        rights = F(a[m]["closing_rights_usd"])
        equity = sum(held[s]*c for s,(_,c) in p[m].items())
        nav = cash+sale+rights+equity
        ledger[m] = dict(cash_usd=cash,pending_usd=sale,equity_usd=equity,rights_usd=rights,
                         walk_usd=walk,fee_usd=fee,nav_usd=nav,
                         return_bp=10_000*(nav/F(a[m]["signal_nav_usd"])-1))
    return ledger, fills


def diff(ledger,x,y):
    return ledger[x]["return_bp"]-ledger[y]["return_bp"]


def flags(lo,hi,arch):
    return dict(strict=int(lo*arch>0 and hi*arch>0), touch=int(0 in (lo,hi)),
                opposite=int(min(lo*arch,hi*arch)<0),contains_zero=int(lo<=0<=hi))


def audit(data, root, require_tie_break=True):
    key_specs = {"bounds":BASE,"thresholds":"signal execution pair mode series",
                 "accounts":BASE+" edge model","control_accounts":"signal execution radius mode model",
                 "controls":"execution "+POOL+" model radius mode",
                 "witnesses":BASE+" edge "+POOL,"witness_fills":BASE+" edge "+POOL+" model",
                 "zero":BASE+" "+POOL}
    files = {f:table(root,f,key) for f,key in key_specs.items()}
    counters = Counter()
    seen = defaultdict(set)

    def verify(file,key,expected):
        seen[file].add(key)
        check(key in files[file], file,key)
        equal(files[file][key],expected,key,file)

    for day, date in DATES.items():
        a,p,g = data[day]
        nx = {m:F(a[m]["signal_nav_usd"]) for m in BOOKS}
        for radius,mode in product(RADII,MODES):
            caps = {k:max(group[-1].values())//(2 if mode=="FREE_CAP" else 1) for k,group in g.items()}
            rows = {}
            for pool,group in g.items():
                c,d,u = terms(group,radius)
                n = caps[pool]
                rows[pool] = [c]*(n//2)+[c+d*u]*(n-n//2)
            ledger, fills = simulate(a,p,g,rows)
            for m in BOOKS:
                verify("control_accounts",(day,date,radius,mode,m),ledger[m])
            for (s,d,m),f in fills.items():
                if f["qty"]:
                    verify("controls",(date,s,d,m,radius,mode),dict(f,capacity=caps[s,d]))
            if (radius,mode)==("0","FULL_CAP"):
                archive = ledger
                for m,r in ledger.items():
                    equal(a[m],{"archive_"+k:v for k,v in r.items() if "archive_"+k in a[m]},m,"archive")
        baseline,_ = simulate(a,p,g,{k:[] for k in g})
        for pair in PAIRS:
            x,y = pair.split("-")
            base = diff(baseline,x,y)
            arch = diff(archive,x,y)
            for mode in MODES:
                first = {s:{"first_loss":"NONE","first_opposite":"NONE"} for s in ("common","independent")}
                for radius in RADII:
                    key = day,date,pair,radius,mode
                    parts = {k:common_local(group,radius,mode,x,y,nx[x],nx[y]) for k,group in g.items()}
                    separate = [separate_local(group,radius,mode,x,y,nx[x],nx[y]) for group in g.values()]
                    lo,hi = [base+sum(v[i][0] for v in parts.values()) for i in (0,1)]
                    outer_lo,outer_hi = [base+sum(v[i] for v in separate) for i in (0,1)]
                    check(outer_lo<=lo<=arch<=hi<=outer_hi,key,"nesting")
                    expected = dict(archive_bp=arch,common_lo_bp=lo,common_hi_bp=hi,
                                    independent_lo_bp=outer_lo,independent_hi_bp=outer_hi,
                                    tighten_lo_bp=lo-outer_lo,tighten_hi_bp=outer_hi-hi,
                                    narrowing_bp=outer_hi-outer_lo-(hi-lo))
                    for s,l,h in (("common",lo,hi),("independent",outer_lo,outer_hi)):
                        marks = flags(l,h,arch)
                        expected.update({s+"_"+k:v for k,v in marks.items()})
                        counters[s+"_strict"] += marks["strict"]
                        for field,event in (("first_loss",not marks["strict"]),("first_opposite",marks["opposite"])):
                            if event and first[s][field]=="NONE":
                                first[s][field]=radius
                    for i,(edge,target) in enumerate((("LO",lo),("HI",hi))):
                        tag = key+(edge,)
                        prices = {}
                        for k,group in g.items():
                            _,n,t = parts[k][i]
                            c,d,u = terms(group,radius)
                            if require_tie_break:
                                verify("witnesses",tag+k,dict(capacity=n,at_close=t,close_usd=c,tail_price_usd=c+d*u))
                            else:
                                r = files["witnesses"][tag+k]
                                n,t = int(r["capacity"]),int(r["at_close"])
                                check(0<=t<=n<=max(group[3].values()) and
                                      (mode=="FREE_CAP" or n==max(group[3].values())),tag,k,"path")
                                verify("witnesses",tag+k,dict(close_usd=c,tail_price_usd=c+d*u))
                            prices[k] = [c]*t+[c+d*u]*(n-t)
                        ledger,fs = simulate(a,p,g,prices)
                        check(diff(ledger,x,y)==target,tag,"edge")
                        for m in BOOKS:
                            verify("accounts",tag+(m,),ledger[m])
                        for k,f in fs.items():
                            verify("witness_fills",tag+k,f)
                    expected["common_zero_attained"] = "YES" if lo<=0<=hi else "NO"
                    verify("bounds",key,expected)
                    if lo<=0<=hi:
                        prices,weights = {},set()
                        for k,group in g.items():
                            r = files["zero"][key+k]
                            seen["zero"].add(key+k)
                            c,d,u=terms(group,radius)
                            n,t1,t2=map(int,(r["capacity"],r["t_lo"],r["t_hi"]))
                            w=F(r["weight_hi"])
                            weights.add(w)
                            check(0<=w<=1 and 0<=min(t1,t2)<=max(t1,t2)<=n<=max(group[3].values())
                                  and (mode=="FREE_CAP" or n==max(group[3].values())),key,k,"zero step")
                            equal(r,dict(close_usd=c,tail_price_usd=c+d*u),key+k,"zero prices")
                            prices[k]=[c+d*u*((1-w)*int(j>=t1)+w*int(j>=t2)) for j in range(n)]
                        check(len(weights)==1 and diff(simulate(a,p,g,prices)[0],x,y)==0,key,"zero witness")
                        counters["zero_scenarios"] += 1
                for s in first:
                    verify("thresholds",(day,date,pair,mode,s),first[s])
    for name in files:
        check(seen[name] == files[name].keys(),name,"key coverage")
    return dict(status="PASS",rows={name:len(f) for name,f in files.items()},**counters)


def mutations(data, root):
    specs = [("witnesses","at_close",lambda r: str(int(r["at_close"])+1), lambda r:
              r["radius"]!="0" and 0<int(r["at_close"])<int(r["capacity"])),
             ("bounds","common_lo_bp",lambda r:r["independent_lo_bp"],lambda r:
              r["tighten_lo_bp"]!="0"),
             ("zero","weight_hi",lambda r:str((1+F(r["weight_hi"]))/2),lambda r:
              0<F(r["weight_hi"])<1 and r["t_lo"]!=r["t_hi"])]
    result = []
    for name,field,replacement,condition in specs:
        with tempfile.TemporaryDirectory() as work:
            folder=Path(work)
            for source in root.glob("*.csv"):
                shutil.copyfile(source,folder/source.name)
            path=folder/(name+".csv")
            with path.open(encoding="utf-8",newline="") as stream:
                lines=list(csv.DictReader(stream))
            row=next(r for r in lines if condition(r))
            replacement_value = replacement(row)
            if name == "zero":
                for item in lines:
                    if all(item[k] == row[k] for k in BASE.split()):
                        item[field] = replacement_value
            else:
                row[field] = replacement_value
            with path.open("w",encoding="utf-8",newline="") as stream:
                out=csv.DictWriter(stream,fieldnames=lines[0],lineterminator="\n")
                out.writeheader()
                out.writerows(lines)
            try:
                audit(data,folder,require_tie_break=name!="witnesses")
            except ValueError as err:
                result.append(dict(file=name,field=field,status="STOP",reason=err.args[0]))
            else:
                raise RuntimeError((name,field,"accepted corruption"))
    return result


if __name__=="__main__":
    try:
        source, result = map(Path,sys.argv[1:])
        data=read_inputs(source)
        print(json.dumps(dict(audit(data,result),mutations=mutations(data,result)),sort_keys=True,indent=2))
    except (ValueError, KeyError, OSError, ArithmeticError, csv.Error, TypeError) as err:
        print(json.dumps(dict(status="STOP",reason=str(err)),ensure_ascii=False,sort_keys=True))
        sys.exit(2)
