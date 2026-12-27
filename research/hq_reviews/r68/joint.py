"""Совместный искусственный пример E и C и независимые проверки математических границ"""
import csv
from fractions import Fraction as Q
from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
JOB = HQ/"r67"
ROLES = JOB/"results"


def module(path):
    spec = spec_from_file_location("_r68_" + path.parent.name + "_" + path.stem, path)
    obj = module_from_spec(spec)
    sys.modules[spec.name] = obj
    spec.loader.exec_module(obj)
    return obj


def need(test, key):
    if not test:
        raise ValueError(key)


def rows(role, name):
    with (ROLES/role/"output"/name).open(encoding="utf-8",newline="") as stream:
        return list(csv.DictReader(stream))


def simulate(model, roles, fixture, tamper=None):
    decision, ledger, actions, prices = roles
    trace = []
    example = fixture.Example()
    def inputs(signal, day):
        income, market, pair = example.inputs(signal,day)
        if day=="2020-01-08" and isinstance(tamper,str):
            if tamper in ("absent","empty","null","unknown","wrong","inconsistent"):
                quote, = [r for r in market["closes"] if r["security_id"]==pair["security_id"]]
                need(quote.pop("source_close_usd")=="63.05",quote)
                changes = {"empty":"","null":None,"unknown":"UNKNOWN","wrong":"83.25"}
                if tamper in changes:
                    quote["source_close_usd"] = changes[tamper]
                if tamper=="inconsistent":
                    quote["cash_failure"] = "false"
            elif tamper=="other_price":
                quote, = [r for r in market["closes"] if r["security_id"]=="SYN.002"]
                need(quote["source_close_usd"]==quote["admissible_close_usd"]=="66.15",quote)
                quote.update(source_close_usd="500.00",admissible_close_usd="500.00")
            else:
                mode, field = tamper.split("_")
                rows = (income if field=="events" else market)[field]
                original, = [r for r in rows if r["security_id"]==pair["security_id"]]
                if mode=="drop":
                    rows.remove(original)
                else:
                    need(mode=="duplicate",mode)
                    rows.append(dict(original))
        return income,market,pair
    def prepare(data, pair, quantity):
        answer = prices.prepare(data,pair,quantity)
        if tamper is True and answer["status"] == "OK" and quantity:
            return dict(answer, quantity=quantity+1)
        return answer
    result = ledger.drive(model, example.windows, example.at_signal, inputs,
                          decision.process, actions.process, prices.process,
                          actions.prepare, prepare, trace.append)
    return result,trace

def states(model, trace, days):
    expected = [(window["signal"],"decision") if i == 0 else (date,"session")
                for window in days.windows
                for i,date in enumerate([window["signal"],*window["days"]])]
    need([(r["date"],r["kind"]) for r in trace] == expected, model+"/calendar")
    account = trace[0]["request"]["account"]
    need(account["cash_micro"] == account["nav_micro"] == 100000000000 and
         not account["stock"] and not account["rights"] and not account["unsettled"], model+"/start")
    series = []
    def append(a):
        stock = sum(q*a["marks_cents"][sid]*10000 for sid,q in a["stock"].items())
        pending = sum(v["amount_micro"] for v in a["unsettled"])
        rights = sum(v["amount_micro"] for v in a["rights"])
        cash,nav = a["cash_micro"],a["nav_micro"]
        need(nav==cash+stock+pending+rights and cash>=0, (model,a["date"],"nav"))
        if model=="C":
            need((stock,pending,rights,cash)==(0,0,0,100000000000),a["date"])
        series.append(dict(model=model,date=a["date"],cash_micro=str(cash),stock_micro=str(stock),
                           pending_micro=str(pending),rights_micro=str(rights),nav_micro=str(nav)))
    append(account)
    for row in trace:
        t = row["date"]
        need(row["model"]==model and row["request"]["account"]==account, (model,t,"state"))
        if row["kind"]=="decision":
            if model=="C":
                need(not row["packet"]["orders"] and not row["packet"]["reserve_micro"],t)
            continue
        reply = row["response"]
        after = reply["advance"]["account"]
        need(after["date"]==t and ("joint" in reply)==(t in days.cases), t)
        if model=="C":
            need(not reply["market"]["fills"] and not reply["advance"]["cost_micro"], t)
        if t in days.cases:
            case = days.cases[t]
            sid = case["security_id"]
            qty = account["stock"].get(sid,0)
            dep = reply["joint"]["dependency"]
            need(dep == dict(date=t,security_id=sid,quantity=qty,applied=qty>0),(t,"receipt"))
            need(after["stock"].get(sid,0)==qty,t)
            earned = [q for q in reply["income"]["earned"] if q["security_id"]==sid]
            need(len(earned)==int(qty>0), (t,"earned"))
            if qty:
                event = case["changes"]["event"]
                price = case["changes"]["close"]["admissible_close_usd"]
                need(earned[0]["amount_micro"]==Q(event["cash_per_share_usd"])*qty*1000000,t)
                need(reply["market"]["prices_cents"][sid]==Q(price)*100,t)
        append(after)
        account=after
    return series


def control():
    roles = [module(ROLES/("sol_"+str(i))/"adapter.py") for i in range(1,5)]
    fixture = module(JOB/"control_case.py")
    sys.modules["adapter"] = roles[1]
    try:
        verify = module(ROLES/"sol_2/journal.py")
    finally:
        del sys.modules["adapter"]
    books = {}
    schedules = fixture.Example()
    archive = rows("sol_2","accounts.csv")
    need(len(archive)==506,"accounts")
    for path in ("nominal","zero"):
        for model in "CE":
            out,trace = simulate(model,roles,fixture)
            need(out["status"]=="OK" and (out["decisions"],out["transitions"])==(12,252),
                 (model,path,out["issues"]))
            series = states(model,trace,schedules)
            need(series==[r for r in archive if r["model"]==model], (model,path,"accounts"))
            saved = ROLES/("sol_2/output/journal_"+model+".jsonl")
            need(trace==[json.loads(line) for line in saved.read_text().splitlines()],(model,path,"all records"))
            books[path,model] = (trace,out["journal_sha256"])
    summary = {}
    for model in "CE":
        left,right = [books[path,model] for path in ("nominal","zero")]
        report = verify.verify_two(model,schedules.windows,*left,*right)
        need(report["status"]=="OK",report)
        summary[model] = dict(last=report["last_common"],decisions=report["decisions"],
                              transitions=report["transitions"],sha256=report["nominal_sha256"],
                              end_nav_micro=left[0][-1]["response"]["advance"]["account"]["nav_micro"])
    lost = [verify.rehash([r for r in books[path,"E"][0] if r["date"]!="2020-06-05"])
            for path in ("nominal","zero")]
    refused = verify.verify_two("E",schedules.windows,*lost[0],*lost[1])
    need(refused["status"]=="STOP","missing day")
    wrong,trace = simulate("E",roles,fixture,True)
    need(wrong["status"]=="STOP" and wrong["last_common"]=="2020-01-07" and
         not any(r["kind"]=="session" and r["date"]=="2020-01-08" for r in trace),"joint")
    mutations = {}
    for model in "EC":
        for case in ("drop_closes","drop_events","duplicate_closes","duplicate_events","other_price",
                     "absent","empty","null","unknown","wrong","inconsistent"):
            result, journal = simulate(model,roles,fixture,case)
            missing = case.startswith("drop") or case in ("absent","empty","null","unknown")
            wanted = "UNKNOWN" if missing else "STOP"
            need(result["status"]==wanted and result["last_common"]=="2020-01-07"
                 and journal[:-1]==books["nominal",model][0][:len(journal)-1]
                 and journal[-2]["date"]=="2020-01-07"
                 and journal[-1]["kind"]=="stop" and journal[-1]["date"]=="2020-01-08"
                 and journal[-1]["status"]==wanted
                 and journal[-1]["account"]==journal[-2]["response"]["advance"]["account"],(model,case,result["issues"]))
            mutations[model+"/"+case] = dict(status=wanted,last=result["last_common"],issues=result["issues"])
    return dict(scope="SYNTHETIC_ONLY",models=summary,missing=refused["issues"],conflict=wrong["issues"],
                input_checks=mutations)


def static():
    detail = rows("sol_1","signal_keys.csv")
    signals = rows("sol_1","signals.csv")
    timeline = rows("sol_4","prices.csv")
    actions = rows("sol_3","actions.csv")
    need(len(signals)==12 and len(detail)==len({(r["signal"],r["security_id"]) for r in detail})==490,"marks")
    need(sum(int(v["missing"]) for v in signals)==1 and
         all(v["active"]==v["active_admitted"]=="16" for v in signals),"active")
    need(len(timeline)==len(actions)==len({r["date"] for r in timeline})==252,"schedule")
    need([(r["date"],r["signal"]) for r in timeline]==[(r["date"],r["signal"]) for r in actions],"aligned")
    seg = {s["signal"]:s for s in signals}
    for price,event in zip(timeline,actions,strict=True):
        n = int(event["known"])
        need(int(price["known"])+int(price["missing"])==n==int(seg[price["signal"]]["known"]),price["date"])
    needs = rows("sol_3","unresolved.csv")
    affected = sorted(r["scenario_key"] for r in needs if r["strict_e_possible"]=="True")
    gaps = rows("sol_4","price_gaps.csv")
    gap_keys = sorted("/".join((r["signal"],r["date"],r["security_id"])) for r in gaps
                      if r["cohort"]=="ACTIVE" and r["source"]=="closes")
    need(len(needs)==14 and len(affected)==3 and affected==gap_keys and
         all(r["c_possible"]=="False" for r in needs),"events")
    need(sum(int(r["known"]) for r in actions)==10319 and sum(int(r["missing"]) for r in timeline)==43,
         "coverage")
    ages = rows("sol_1","exit_conditions.csv")
    checks = [r for r in ages if r["purpose"]=="REQUIRED_IF_HELD"]
    attempts = rows("sol_4","exit_attempts.csv")
    actual = [r for r in attempts if r["security_id"]=="CUSIP.717081103"]
    need(len(checks)==len(actual)==6,"exits")
    matched = []
    for left,right in zip(checks,actual,strict=True):
        need(left["signal"]==right["signal"] and left["execution"]==right["date"] and
             left["security_id"]==right["security_id"] and left["confirmed_sale"]=="UNKNOWN","binding")
        cap = "UNKNOWN"
        if left["price_condition"]=="UNKNOWN":
            need(right["price_status"]=="UNKNOWN" and not right["mark_cents"] and
                 not right["execution_cents"] and right["signal"]=="2020-11-30","missing")
        else:
            need(all(left[k]==right[k] for k in ("sell_limit_cents","mark_cents","close_cents")) and
                 left["close_cents"]==right["execution_cents"],left["signal"])
            p = int(left["close_cents"])
            limit = (95*int(left["mark_cents"])+99)//100
            cap = Q(p-limit,p)
            need(int(left["sell_limit_cents"])==limit and cap==Q(right["max_shift_inclusive_fraction"])
                 and cap>=Q(1,100),left["signal"])
        matched.append(dict(date=left["execution"],signal=left["signal"],limit=left["sell_limit_cents"],
                            price=left["close_cents"],max_fraction=str(cap)))
    episodes = rows("sol_4","exit_episodes.csv")
    need(len(episodes)==52 and len(rows("sol_4","exit_regimes.csv"))==55,"episodes")
    later = [r["security_id"] for r in episodes if r["base_first_date"]!=r["one_pct_first_date"]]
    need(len(later)==3 and all(r["unknown_dependency_in_stress_range"]=="False" for r in episodes),"stress")
    return dict(observed_marks=489,all_marks=490,strict_e_if_reached=affected,
                matches=matched,moved_exits=later,scope="STATIC_ONLY")


def risk():
    agent = module(ROLES/"astra/adapter.py")
    examples = []
    def test(name, weights, x, y):
        def nav(loss):
            return None if loss is None else (100000-loss)*1000000
        data = [dict(scenario=str(i),weight=w,x_low=nav(a),x_high=nav(a),y_low=nav(b),y_high=nav(b))
                for i,(w,a,b) in enumerate(zip(weights,x,y,strict=True))]
        report = agent.analyze(data,"19/20")
        need(report["status"]=="OK",name)
        analysis = {(d["object"],d["metric"]):d for d in report["rows"]}
        examples.append(dict(case=name,rows=data,result=report["rows"]))
        def expect(obj, metric, low, high=None, closed=(True,True)):
            r = analysis[obj,metric]
            need((r["lo"],r["hi"])==(str(low),str(low if high is None else high)) and
                 (r["lo_closed"],r["hi_closed"])==closed,(name,obj,metric,r))
        return expect
    masses = ["1/9","4/9","4/9"]
    full = test("coarse",masses,[30000,0,10000],[10000,25000,0])
    for m in ("VAR_USD","ES_USD"):
        for o,v in zip(("X","Y","X_MINUS_Y","PAIRED"),(30000,25000,5000,20000),strict=True):
            full(o,m,v)
    full("X","P10","1/9")
    full("Y","P25",0)
    for name,p,var,es in (("equal",Q(1,20),0,30000),("below",Q(1,50),0,12000)):
        case = test(name,[str(p),str(1-p)],[30000,0],[0,0])
        case("X","VAR_USD",var)
        case("X","ES_USD",es)
    part = test("unknown",masses,[None,0,10000],[10000,25000,0])
    part("X","ES_USD",10000,100000,(True,False))
    part("X","P10",0,"1/9")
    part("X","MEAN_LOG_BP","-INF","+INF",(False,False))
    return dict(alpha="19/20",scope="SYNTHETIC_ONLY",examples=examples)


if __name__ == "__main__":
    if len(sys.argv)!=2:
        raise SystemExit("output directory")
    folder = Path(sys.argv[1])
    folder.mkdir()
    for part in (static,risk,control):
        answer = part()
        (folder/(part.__name__+".json")).write_text(json.dumps(answer,ensure_ascii=False,
            sort_keys=True,indent=2)+"\n",encoding="utf-8")
        print("MATCH",part.__name__)
