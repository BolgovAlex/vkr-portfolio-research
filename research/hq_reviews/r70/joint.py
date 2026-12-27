"""Сверка разложения роста, границ оборота и входов контроля без торговых решений"""
from csv import DictReader, DictWriter
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROLES = HQ/"r69/results"
DATA = HQ/"r68/shared"
PAIRS = ("B-M","B-H","H-M")


def need(ok,key):
    if not ok:
        raise ValueError(key)


def read(path):
    with path.open(encoding="utf-8",newline="") as src:
        return list(DictReader(src))


def write(rows,dest):
    with dest.open("x", encoding="utf-8", newline="") as out:
        wr = DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
        wr.writeheader()
        wr.writerows(rows)


def result(who,name):
    return read(ROLES/who/"output"/(name+".csv"))


def dec(q):
    return D(q.numerator)/q.denominator if isinstance(q,Q) else D(q)


def fmt(q):
    return format(dec(q),".12f")


def module(path):
    name = "joint_"+path.parent.name+"_"+path.stem
    spec = spec_from_file_location(name,path)
    mod = module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def input_checks():
    # Только исходный срез без количества. Не вызывать prepare или drive на рыночной ленте
    feed = module(HQ/"r69/feed.py")
    pins = json.loads((HQ/"r69/slices.json").read_bytes())
    actions = module(ROLES/"sol_3/adapter.py")
    quotes = module(ROLES/"sol_4/adapter.py")
    checks = []
    for path in feed.PATHS:
        data = feed.Feed(path)
        for t,case in sorted(data.cases.items()):
            left,right,pair = data.inputs(case["signal"],t)
            signed = pins["sessions"][t]
            need(pair==case==pins["cases"][t] and feed.digest(pair)==signed["pair"],(path,t))
            for which,source,api in (("actions",left,actions),("prices",right,quotes)):
                need(feed.digest(source)==signed[which],(t,which))
                ok = api.validate(source,pair)
                need(ok=={"status":"OK"},(path,t,which,ok))
                need(feed.digest(source)==signed[which] and feed.digest(pair)==signed["pair"],(t,"mutation"))
                checks.append(dict(path=path,date=t,security_id=case["security_id"],side=which,
                                   input_hash=signed[which],validation=ok["status"],authorization="NOT_GRANTED"))
    need(len(checks)==12,"checks")
    return checks


def by_key(rows,*cols):
    view = {tuple(r[k] for k in cols): r for r in rows}
    need(len(view)==len(rows),cols)
    return view


def close(x,y,key):
    need(abs(dec(x)-dec(y))<D("0.00000000001"),(x,y,key))


def movements(accounts,batches,fills):
    rotation = by_key(result("sol_1","rotation"),"model","signal")
    annual = by_key(result("sol_1","annual"),"model")
    parts = ("net_move","mandatory_add","exchange","gross")
    sums = {}
    need(len(rotation)==len(batches)==36,"36 batches")
    for model in "BHM":
        group = [k for k in batches if k[0]==model]
        need(len(group)==12,model)
        for k in group:
            data = [r for r in fills if (r["model"],r["signal"])==k]
            values = [int(r["filled"])*int(r["close_cents"])*10000 for r in data]
            forced = sum(-v for r,v in zip(data,values) if r["required_exit"]=="True" and v<0)
            gross = sum(map(abs,values))
            net = sum(values)
            floor = net+2*max(forced,-net)
            denom = int(accounts[model,batches[k]["execution"]]["nav_micro"])+sum(int(r["fee_micro"]) for r in data)
            need(denom==int(rotation[k]["nav_before_micro"]) and gross>=floor>=abs(net),k)
            for name,v in zip(parts,(abs(net),floor-abs(net),gross-floor,gross)):
                need(int(rotation[k][name+"_micro"])==v and Q(rotation[k][name+"_ratio"])==Q(v,denom),(name,k))
                sums[model,name] = sums.get((model,name),0)+Q(v,denom)
        for name in parts:
            need(sums[model,name]==Q(annual[model,][name+"_ratio"]),(model,name))
    for row in result("sol_1","limits"):
        m = row["model"]
        gap = max(Q(0),sums[m,"gross"]-sums["M","gross"]-Q(1,4))
        capacity = sorted((Q(r["exchange_ratio"]) for (book,_),r in rotation.items() if book==m),reverse=True)
        k = next(i for i in range(13) if sum(capacity[:i])>=gap)
        need(gap==Q(row["required_reduction_ratio"]) and int(row["minimum_changed_batches"])==k,m)
        need(Q(row["exchange_fraction_to_remove"])==gap/sums[m,"exchange"],m)
    return sums


def contrasts(accounts,batches,fills):
    motion = movements(accounts,batches,fills)
    prior = by_key(read(HQ/"r69/inputs/comparison.csv"),"pair","calendar")
    detail = result("astra","date_issue")
    by_key(detail,"pair","date","security_id")
    totals = []
    for row in result("astra","periods"):
        if row["period"] not in ("year","completed_sum"):
            continue
        p,t,a,b = (row[key] for key in ("pair","period","start","end"))
        left,right = p.split("-")
        base = prior[p,"execution_11" if t=="completed_sum" else "calendar_12"]
        rows = [r for r in detail if r["pair"]==p and a<r["date"]<=b]
        need(len({r["date"] for r in rows})==int(row["sessions"])==(252 if t=="year" else 231),p)
        nav = lambda m,d: int(accounts[m,d]["nav_micro"])
        growth = (D(nav(left,b)*nav(right,a))/D(nav(left,a)*nav(right,b))).ln()*10000
        dollars = nav(left,b)-nav(left,a)-nav(right,b)+nav(right,a)
        close(growth,base["log_total_bp"],p)
        rec = dict(pair=p,period=t,start=a,end=b,days=row["sessions"],gap_micro=dollars,log_gap_bp=fmt(growth))
        for kind in ("price","earned","fee"):
            for unit in ("_micro","_bp"):
                key = kind+unit
                value = sum(D(r[key]) for r in rows)
                close(value,row[key],key)
                rec[key] = int(value) if unit=="_micro" else fmt(value)
        need(sum(rec[k+"_micro"] for k in ("price","earned","fee"))==dollars,(p,t))
        close(sum(D(rec[k+"_bp"]) for k in ("price","earned","fee")),growth,p)
        if t=="year":
            for k in ("net_move","mandatory_add","exchange","gross"):
                rec[k+"_pp"] = fmt((motion[left,k]-motion[right,k])*100)
            close(rec["gross_pp"],base["turnover_gap_pp"],p)
        totals.append(rec)
    keyed = by_key(totals,"pair","period")
    need(len(keyed)==6,"pairs")
    for period in ("year","completed_sum"):
        a,b,c = (keyed[p,period] for p in PAIRS)
        for k in a:
            if k.endswith(("_bp","_micro","_pp")):
                close(a[k],D(b[k])+D(c[k]),(period,k))
    return sorted(totals,key=lambda r: r["period"],reverse=True)


def liquidity(accounts,batches,fills):
    delay = by_key(result("sol_3","delays"),"model","signal","lag_sessions")
    threshold = by_key(result("sol_3","thresholds"),"model","signal")
    prices = by_key(result("sol_4","cash_frontier"),"model","signal")
    payouts = [r for r in read(DATA/"dividends.csv") if r["kind"]=="paid"]
    need(len(prices)==len(threshold)==36 and len(delay)==36*253,"coverage")
    caps = {}
    trades = []
    for r in fills:
        n,c,limit = (int(r[k]) for k in ("filled","close_cents","limit_cents"))
        side = 1 if n>0 else -1
        key = r["execution"],r["security_id"],side
        margin = Q((limit-c)*side*10000,c)
        caps[key] = min(margin,caps.get(key,margin))
        date = r["execution"] if n>0 else r["release"]
        need(date and margin>=0,key)
        trades.append((r["model"],date,key,Q(abs(n)*c*(10000+side*3),10000)))
    price = min(caps.values())
    out = []
    for k,batch in sorted(batches.items()):
        model,date = k
        days = sorted(d for m,d in accounts if m==model and d<=date)
        age = {d:i for i,d in enumerate(reversed(days))}
        payments = [(age[r["date"]],int(r["amount_micro"])) for r in payouts
                    if r["model"]==model and r["date"]<=date]
        cash,rights = (int(accounts[k][col]) for col in ("cash_micro","rights_micro"))
        spare = cash-int(batch["reserve_micro"])
        need(spare==int(prices[k]["base_slack_micro"])==int(threshold[k]["base_margin_micro"])>=0,k)
        margins = []
        for lag in range(253):
            pending = sum(v for a,v in payments if a<lag)
            row = delay[model,date,str(lag)]
            need(int(row["margin_micro"])==spare-pending and int(row["rights_after_delay_micro"])==rights+pending
                 and int(row["cash_after_delay_micro"])==cash-pending and row["nav_micro"]==accounts[k]["nav_micro"],(k,lag))
            margins.append(spare-pending)
        last = max(i for i,v in enumerate(margins) if v>=0)
        first = "" if last==252 else str(last+1)
        need(last==int(threshold[k]["last_ok_lag"]) and first==threshold[k]["first_short_lag"],k)
        slopes = [(key,rate) for m,d,key,rate in trades if m==model and d<=date]
        slope = sum((v for _,v in slopes),Q(0))
        need(slope==Q(prices[k]["net_cost_micro_per_bp"]),k)
        bound = Q(spare)/slope if slope else None
        if slope:
            need(bound==Q(prices[k]["uniform_cash_cap_bp"]),k)
        def keyed(r):
            return spare-sum(min(caps[key],r)*v for key,v in slopes)
        need(keyed(100)==Q(prices[k]["keywise_slack_at_100bp_micro"]),k)
        limit = Q(prices[k]["keywise_signal_max_bp"])
        need(keyed(limit)>=0 and (limit==100 or (keyed(limit)==0 and keyed(limit+Q(1,10**9))<0)),k)
        need(spare-slope*price==Q(prices[k]["uniform_slack_at_full_period_price_cap_micro"]),k)
        out.append(dict(model=model,signal=date,spare_micro=spare,last_ok_lag=last,slack_micro=margins[last],
                        first_short_lag=first,first_short_micro=margins[last+1] if first else "",
                        uniform_price_only_bp=fmt(price),cash_cost_micro_per_bp=fmt(slope),
                        cash_only_bp=fmt(bound) if bound is not None else "",keywise_bp=fmt(limit),
                        slack_at_price_limit_usd=fmt((spare-slope*price)/1000000),
                        slack_at_4bp_usd=fmt((spare-slope*4)/1000000)))
    need(price>4 and sum(D(r["slack_at_price_limit_usd"])<0 for r in out)==22,"cap")
    need([r["signal"] for r in out if D(r["slack_at_4bp_usd"])<0]==["2020-11-30"],"4 bp")
    return out



def artificial():
    from copy import deepcopy
    sys.path.insert(0,str(ROLES/"sol_2"))
    import experiment
    import journal
    sys.path.pop(0)
    actions = module(ROLES/"sol_3/adapter.py")
    quotes = module(ROLES/"sol_4/adapter.py")

    def build(model, fault=""):
        test = experiment.Fixture(model)
        pins = test.pins
        need(pins["status"]=="SYNTHETIC_ONLY" and len(pins["cases"])==3,model)
        locks = {}
        for day,pair in pins["cases"].items():
            need(pair["scope"]=="SYNTHETIC_ONLY" and pair["security_id"].startswith("SYN."),day)
            locks[day] = quotes.row_locks(test.source.inputs(pair["signal"],day)[1])

        def rights(data,pair,quantity):
            if fault=="duplicate":
                data = deepcopy(data)
                data["events"].append(deepcopy(data["events"][0]))
            return actions._prepare(data,pair,quantity,pins,"SYNTHETIC_ONLY")

        def prices(data,pair,quantity):
            if fault=="missing":
                data = deepcopy(data)
                data["closes"] = [r for r in data["closes"] if r["security_id"]!=pair["security_id"]]
            return quotes._prepare(data,pair,quantity,pins,locks)

        test.prepare_actions = rights
        test.prepare_prices = prices
        test.handlers.update(rights=actions.process,close=quotes.process)
        return test, test.run()

    summary = []
    for model in ("C","E"):
        left,a = build(model)
        right,b = build(model)
        need(a["status"]==b["status"]=="OK" and a==b,(model,a.get("issues"),b.get("issues")))
        need(len(left.rows)==264 and left.rows==right.rows,model)
        saved = [json.loads(row) for row in (ROLES/"sol_2/output"/f"journal_{model}.jsonl").read_bytes().splitlines()]
        need(saved==left.rows,("saved synthetic",model))

        def compare(test, rows, tip, status, other=None):
            second = (right.rows,b["journal_sha256"]) if other is None else other
            audit = journal._verify_two_bound(left.pins,model,left.source.windows,rows,tip,*second)
            need(audit["status"]==status,(test,model,audit.get("issues")))
            summary.append(dict(model=model,test=test,status=status,accepted=audit["common_records"],
                                last_date=audit["last_common"],source="SYNTHETIC_ONLY"))
            return audit

        good = compare("combined",left.rows,a["journal_sha256"],"OK")
        need(good["common_records"]==264,model)
        for day in left.pins["cases"]:
            item = experiment.session(left.rows,day)["response"]["joint"]
            need((item["dependency"]["quantity"]>0)==(model=="E"),day)
        before = experiment.session(left.rows,"2020-01-07")["response"]["advance"]["account"]
        for fault,status in [("duplicate","STOP"),("missing","UNKNOWN")]:
            test,out = build(model,fault)
            need(out["status"]==status and test.rows[-1]["kind"]=="stop" and
                 test.rows[:-1]==left.rows[:5] and test.saved_account==before and
                 test.calls[-1]==["inputs",test.first],(model,fault,out.get("issues"),test.calls[-1]))
            summary.append(dict(model=model,test=fault,status=status,accepted=5,
                                last_date=before["date"],source="SYNTHETIC_ONLY"))

        for fault,status in [("omit_pair","UNKNOWN"),("omit_date","STOP")]:
            changed = deepcopy(left.rows)
            row = experiment.session(changed,left.first)
            if fault=="omit_date":
                changed.remove(row)
            else:
                row["response"]["source"][2] = None
                row["response"].pop("joint")
            rows,tip = experiment.reseal(changed)
            audit = compare(fault,rows,tip,status,(deepcopy(rows),tip))
            need(audit["common_records"]==5 and audit["account"]==before,(fault,model))

        if model=="C":
            # Обе копии C объявлены E. Во второй пробе цели E есть, все покупки удалены
            first_e = json.loads((ROLES/"sol_2/output/journal_E.jsonl").read_bytes().splitlines()[0])
            need(len(first_e["packet"]["orders"])==16 and first_e["date"]==saved[0]["date"],"first E")
            for fault in ("C_as_E","E_without_orders"):
                fake = json.loads(json.dumps(left.rows).replace('"model": "C"','"model": "E"'))
                if fault=="E_without_orders":
                    for name in ("packet","response"):
                        for field in ("evidence","targets"):
                            fake[0][name][field] = deepcopy(first_e[name][field])
                    fake[0]["packet_sha256"] = experiment.adapter.bridge().walker().digest(fake[0]["packet"])
                fake,wrong_tip = experiment.reseal(fake)
                audit = journal._verify_two_bound(left.pins,"E",left.source.windows,
                                                  fake,wrong_tip,deepcopy(fake),wrong_tip)
                need(audit["status"]=="STOP" and audit["common_records"]==0 and
                     audit["last_common"]=="2019-12-31" and audit["account"]["model"]=="E" and
                     audit["account"]["cash_micro"]==100000000000 and not audit["account"]["stock"],
                     (fault,audit["status"],audit["common_records"],audit["last_common"]))
                summary.append(dict(model="E",test=fault,status=audit["status"],accepted=0,
                                    last_date=audit["last_common"],source="SYNTHETIC_ONLY"))
    return summary

def main(dest):
    accounts = by_key(read(DATA/"accounts.csv"),"model","date")
    batches = by_key(read(DATA/"batches.csv"),"model","signal")
    fills = [r for r in read(DATA/"orders.csv") if int(r["filled"])]
    need(len(accounts)==759 and len(fills)==409,"books")
    with localcontext() as ctx:
        ctx.prec = 60
        pairs = contrasts(accounts,batches,fills)
        margins = liquidity(accounts,batches,fills)
    slices = input_checks()
    tests = artificial()
    dest.mkdir()
    write(pairs,dest/"comparison.csv")
    write(margins,dest/"reserves.csv")
    write(slices,dest/"slices.csv")
    write(tests,dest/"artificial.csv")
    print("MATCH 6 contrasts, 36 reserves, 9108 delays, 12 validations, 12 synthetic checks. E/C NOT_GRANTED")


if __name__=="__main__":
    main(Path(sys.argv[1]))
