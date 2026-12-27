"""Отдельный опыт с общей системой уравнений Келли. По умолчанию выполняется только проверка готовности"""
from fractions import Fraction
from pathlib import Path
import csv
import json
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
RUNTIME = HERE/"annual_runtime"
OLD = HERE.parents[1]/"r62"
sys.path[:0] = [str(RUNTIME),str(HERE),str(OLD)]
import prefix_check
import order_gate
import authorization
import scenario_day as daily
from scenario_day import p, g, b, require, auth

require(g is order_gate and auth is authorization and
        all(Path(m.__file__).resolve().parent==RUNTIME for m in (g,auth)),"RUNTIME")

BASE = "55c46ddf45a8c58dd33cad91bcb1a2587fcdd8b1"
PILOT = g.HQ/"r25/pilot/nominal"
END = "2020-12-30"


def read(file):
    with file.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ready():
    require(auth.git("merge-base",BASE,"HEAD")==BASE,"BASE")
    anchors = {}
    for number in (59,60,61,62,63,64,65,66,67):
        kit = g.HQ/("r"+str(number))/"kit.sha256"
        require(auth.git("rev-parse",BASE+":"+auth.rel(kit))==auth.git("hash-object",str(kit)),"KIT")
        for line in kit.read_text().splitlines():
            fingerprint,name = line.split("  ",1)
            require(g.digest(auth.ROOT/name)==fingerprint,name)
        anchors[str(number)] = g.digest(kit)
    manifest = g.HQ/"r58/inputs/manifest.csv"
    require(g.digest(manifest)=="ec22ba6bceea9f9174d11afbb9eb6addb9dae6d2272aaf5738a65ca1e0994862",
            "INPUT_LOCK")
    for row in read(manifest):
        require(row["sha256"]==g.digest(auth.ROOT/row["path"]),row["path"])
    for folder in ("r58","r59","r60","r61","r62","r63","r64","r65","r66"):
        name = "research/hq_reviews/"+folder
        require(auth.git("rev-parse","HEAD:"+name)==auth.git("rev-parse",BASE+":"+name),"OLD_TREE")
    require(p.proposals()==json.loads((OLD/"inputs/joint_proposals.json").read_bytes()),"PROPOSALS")
    require(auth.git("rev-parse",BASE+":"+auth.rel(auth.PROTOCOL))==
            auth.git("hash-object",str(auth.PROTOCOL)),"PROTOCOL")
    require(b is g.probe.bridge and b is g.DECISION.bridge_module() and
            p.role("sol_2").components().decision.bridge_module() is b,"DECISION_ROUTING")
    require(b.load("astra").HERE==g.KELLY,"KELLY_RELEASE")
    reference = read(g.HQ/"r61/inputs/first_inputs.csv")
    keys = []
    for path in ("nominal","zero"):
        data = b.Data(path)
        for slot in [s for s in g.schedule() if s["path"]==path][:3]:
            model = slot["model"]
            request = dict(op="decision",path=path,slot=slot["slot"],date=slot["signal"],
                           model=model,account=b.kit.start(model))
            logs = []
            with TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                answer = g.DECISION.process(request,data,root/"case",None,logs.append)
                require(answer["status"]=="STOP" and logs[-1]["phase"]=="execute" and
                        "NOT_GRANTED" in answer["issues"][0]["reason"],"GATE")
                ticket = logs[0]["ticket"]
                g.check_ticket(ticket,slot,root)
                previous = reference[len(keys)]
                require(ticket["request_sha256"]==previous["stage"] and previous["path"]==path and
                        previous["model"]==model and int(previous["slot"])==slot["slot"],"FIRST_INPUTS")
                require((previous["ticket"]==ticket["task_id"])==(model=="M"),"TICKET_VERSION")
                keys.append(ticket["task_id"])
    require(len(keys)==len(set(keys))==6,"FIRST_TICKETS")
    return dict(base=BASE,trial=g.TRIAL,protocol=g.digest(auth.PROTOCOL),grid=g.LOCK,plan=p.PIN,
                initial=keys,environment=g.probe.environment(),kits=anchors,solves=0,
                code={name:g.digest(g.HERE/name) for name in
                      ("annual.py","audit.py","tests.py","prefix_check.py","program.json",
                       "annual_runtime/order_gate.py","annual_runtime/authorization.py")})


def verify_first_quarter(root):
    count = 0
    for model in "HBM":
        given = [r for r in read(OLD/"fixed/daily.csv") if r["model"]==model]
        observed = [r for r in read(root/model/"daily.csv") if r["date"]<="2020-03-31"]
        require(len(observed)==len(given)==63,model+"/QUARTER")
        for a,v in zip(given,observed,strict=True):
            require(v["book"]==model and a["date"]==v["date"],model+"/DATE")
            for name,col in (("nav","nav"),("equity","equity"),("cash","settled"),
                             ("pending","unsettled"),("rights","rights")):
                require(Fraction(v[f"archive_{col}_usd"])*1_000_000==int(a[name]),
                        model+"/"+v["date"]+"/"+name)
            count += 1
        rows = [r for r in read(OLD/"fixed/orders.csv") if r["model"]==model]
        fills = [r for r in read(root/model/"fills.csv") if r["execution"]<="2020-03-31"]
        orders = [r for r in read(root/model/"submitted.csv") if r["execution"]<="2020-03-31"]
        for a,f,o in zip(rows,fills,orders,strict=True):
            key = model+"/"+a["date"]+"/"+a["security_id"]
            require(all(x["model"]==model and x["signal"]==a["signal"] and x["execution"]==a["date"]
                        and x["security_id"]==a["security_id"] for x in (f,o)),key)
            require(int(o["signed_order"])==int(a["order"]) and
                    Fraction(o["order_limit_usd"])*100==int(a["limit_cents"]) and
                    int(f["archived_fill"])==int(a["fill"]) and
                    Fraction(f["fill_price_usd"])*100==int(a["close_cents"]) and
                    Fraction(f["commission_usd"])*1_000_000==int(a["fee_micro"]),key+"/FILL")
    return count


def pilot_report(folder, ledger):
    result = ledger.compare_pilot(folder,PILOT)
    difference = result["first_difference"]
    # Сортировка pilot_pairs идет по моменту события, затем по фазе, книге и номеру
    # 106 целей, 64 подачи, 30 исполнений и 66 оценок до 31 января включительно
    elapsed = result["matched_rows"]
    verified = (
        elapsed>=266 and (result["matched_daily_through"] or "")>="2020-01-31" and
        (difference is None or difference["date"]>"2020-01-31"))
    return dict(january=dict(end="2020-01-31",status="OK" if verified else result["status"],
                             matched_rows=min(266,elapsed)),pilot=result)


def confirm_pilot(report):
    pilot = report["pilot"]
    require(report["january"]["status"]=="OK" and pilot["status"]=="OK" and
            pilot["matched_rows"]==303 and pilot["matched_daily_through"]=="2020-02-03",
            "PILOT/"+str(pilot["first_difference"] or pilot.get("issues")))


def early_pilot(folder, ledger):
    used = ledger.components()
    tables = used.journal
    rows = {m:{name:[] for name in tables.HEADERS} for m in "HBM"}
    sidecars = {name:[] for name in tables.CHECKS}
    issues = []
    for model in rows:
        first = used.walk.empty_account(model,ledger.PILOT_START)
        rows[model]["daily"].append(tables.account_row(first))
    for entry in tables.read_journal(folder/"journal.jsonl"):
        if entry["kind"]=="decision" and entry["date"]<=ledger.PILOT_SIGNAL:
            tables.decision_rows(entry,rows[entry["model"]],issues)
        if entry["kind"]=="session" and entry["date"]<=ledger.PILOT_END:
            tables.session_rows(entry,rows[entry["model"]],sidecars)
    require(not issues,"PILOT_MARKS/"+str(issues[:1]))
    with TemporaryDirectory() as tmp:
        for model in rows:
            dest = Path(tmp)/model
            dest.mkdir()
            for name,headers in tables.HEADERS.items():
                tables.write_csv(dest/(name+".csv"),headers,rows[model][name])
        return pilot_report(Path(tmp),ledger)


def controls(root, ledger, publish=False):
    state = json.loads((root/"status.json").read_bytes())
    require(state["canonical_status"]=="OK" and not state["canonical_issues"] and
            state["last_common"]==END and not state.get("next_decision_issues"), "CANONICAL")
    pilot = pilot_report(root,ledger)
    if publish:
        g.persist(root.parent/(root.name+"_pilot.json"),pilot)
    confirm_pilot(pilot)
    return dict(**pilot,quarter=verify_first_quarter(root))


def event_file(row):
    return row["model"]+"_"+row["key"].replace("/","_")+"_"+row["phase"]+".json"


def boundary(path, days, offers, journal, directory, last):
    """Первая фактическая зависимость на совместно завершенных сессиях"""
    require(last in days and days==sorted(set(days)),"COMMON_DATE")
    pairs = {a["assumption"]["date"]:a for a in offers if a["path"]==path}
    active = {day for day in pairs if day<=last}
    expected = {(day,m) for day in active for m in "HBM"}
    files,uses,terms = set(),[],[]
    for day in sorted(active):
        pair = pairs[day]
        original = pair["original"]
        terms.append(dict(key=pair["key"],proposal_sha256=p.fingerprint(pair),
                          source_cash=original["event"]["usability"],
                          source_price=original["close"]["admissible"],
                          actual="UNKNOWN",scenario=pair["assumption"]["scenario"]))
    for entry in journal:
        if entry["kind"]!="session" or entry["date"] not in active:
            continue
        model,day = entry["model"],entry["date"]
        require((day,model) in expected and entry["path"]==path,"DAY_ORDER")
        expected.remove((day,model))
        pair = pairs[day]
        a = pair["assumption"]
        sid,key = a["security_id"],pair["key"]
        req,reply = entry["request"],entry["response"]
        before = req["account"]["stock"].get(sid,0)
        after = reply["advance"]["account"]["stock"].get(sid,0)
        require(req["signal"]==a["signal"] and not req["orders"] and
                type(before) is int and before>=0 and after==before and reply["status"]=="OK",key)
        price = Fraction(a["nominal_close_usd"])*100 if before else None
        claim = before*Fraction(a["historical_share_usd"])*1_000_000
        income = [e for e in reply["income"]["earned"] if e["security_id"]==sid]
        due = [dict(origin=day,security_id=sid,planned=a["scheduled"],amount_micro=claim)] if before else []
        require(claim.denominator==1 and (price is None or price.denominator==1) and
                income==due and reply["market"]["prices_cents"].get(sid)==price,key+"/CASH_PRICE")
        scope = "SYNTHETIC_ONLY" if sid.startswith("SYNTHETIC.") else "MODEL_ASSUMPTION"
        base = dict(path=path,model=model,key=key,scope=scope,actual="UNKNOWN",quantity_before=before,
                    dependent=bool(before),proposal_sha256=p.fingerprint(pair))
        result = dict(base,phase="result",status="OK",quantity_after=after,claim_micro=int(claim),
                      used_price_cents=int(price) if price is not None else None)
        for record in (dict(base,phase="input"),result):
            name = event_file(record)
            target = directory/name
            require(target.is_file() and p.fingerprint(json.loads(target.read_bytes()))==
                    p.fingerprint(record),key+"/EVENT_LOG")
            files.add(name)
        if before:
            uses.append(dict(date=day,model=model,security_id=sid,quantity=before,
                             price_cents=int(price),claim_micro=int(claim),scheduled=a["scheduled"]))
    require(not expected,"MISSING_SESSION")
    if last==days[-1]:
        require({f.name for f in directory.iterdir()}==files,"EVENT_FILES")
    first = min((v["date"] for v in uses),default=None)
    return dict(first_dependency=first,last_without_extra_terms=days[days.index(first)-1] if first else last,
                last_common=last,uses=uses,terms=terms,checked=len(files)//2)


def dependencies(root, path, ledger, last):
    grid = g.schedule()
    days = sorted({s["signal"] for s in grid}|{day for s in grid for day in s["days"]})
    proposals = json.loads((OLD/"inputs/joint_proposals.json").read_bytes())
    require(len(proposals)==6 and len(days)==253 and days[-1]==END,"SCENARIO_GRID")
    journal = ledger.components().journal.read_journal(root/path/"journal.jsonl")
    return boundary(path,days,proposals,journal,root/(path+"_dependencies"),last)


def movement(root, path, attempt, ledger):
    records = root/(path+"_commands")
    folder = root/path
    events = root/(path+"_dependencies")
    events.mkdir()
    def save(row):
        g.persist(events/event_file(row),row)
    controller = attempt.begin(path,folder,records)
    data = daily.ScenarioData(path,attempt,save)
    slots = [dict(s,authorization="GRANTED") for s in controller.grid]
    def execute_ticket(ticket):
        if controller.count==6:
            checkpoint = early_pilot(folder,ledger)
            g.persist(root/(path+"_early.json"),checkpoint)
            confirm_pilot(checkpoint)
        return controller(ticket)
    result = ledger.run_path(path,slots,data,execute_ticket,folder)
    g.persist(root/(path+"_result.json"),result)
    if result.get("last_common"):
        g.persist(root/(path+"_boundary.json"),dependencies(root,path,ledger,result["last_common"]))
        prior = prefix_check.compare(folder,result["last_common"])
        g.persist(root/(path+"_prefix.json"),prior)
        error = prefix_check.failure(path,prior)
        if error:
            raise ValueError(error)
    require(result["status"]=="OK",path+"/INCOMPLETE")
    controls_path = controls(folder,ledger,publish=True)
    require(json.loads((root/(path+"_early.json")).read_bytes())==
            {k:controls_path[k] for k in ("january","pilot")},"PILOT_CHANGED")
    g.persist(root/(path+"_control.json"),controls_path)
    attempt.complete(controller)
    print(path,result["last_common"],controller.count,flush=True)


def paired_checks(root, matched):
    require(matched["status"]=="OK" and matched["equal"] and matched["files_compared"]==12,
            "ZERO_CONTROL")
    def files(path):
        return [(row["ticket"]["model"],row["ticket"]["date"],
                 row["ticket"]["request_sha256"],row["ticket"]["files"])
                for f in sorted((root/(path+"_commands")).glob("*/before.json"))
                for row in (json.loads(f.read_bytes()),)]
    nominal,zero = files("nominal"),files("zero")
    require(len(nominal)==36 and nominal==zero,"DECISION_INPUTS")
    left,right = [json.loads((root/(path+"_boundary.json")).read_bytes()) for path in ("nominal","zero")]
    def normalized(report):
        return dict(report,terms=[{k:v for k,v in row.items() if k!="proposal_sha256"}
                                  for row in report["terms"]])
    require(normalized(left)==normalized(right) and left["checked"]==9 and left["last_common"]==END,
            "SCENARIO_USAGE")


def final_measures(root, ledger):
    matched = ledger.compare_paths(root/"nominal",root/"zero")
    g.persist(root/"checks.json",matched)
    paired_checks(root,matched)
    report = p.role("sol_1").measure(root/"nominal",END)
    require(report["status"]=="OK" and report["last_common"]==END and
            all(report["accounts"][m]["transitions"]==252 for m in "HBM"), "METRICS")
    g.persist(root/"measures.json",report)


def execute(root):
    require(root.is_absolute() and not root.exists() and auth.ROOT not in root.resolve().parents,"OUT")
    require(ready()==json.loads((g.HERE/"annual_inputs.json").read_bytes()),"PREPARATION")
    grant = json.loads(auth.DECISION.read_bytes())
    require(grant.get("manifest")==g.digest(g.HERE/"annual_inputs.json"),"INPUT_RECEIPT")
    ledger = p.role("sol_2")
    root.mkdir()
    report = dict(trial=g.TRIAL,start=None,status="STOP",annual_risk="UNKNOWN")
    try:
        attempt = auth.Attempt()
        report["start"] = attempt.start
        for path in ("nominal","zero"):
            movement(root,path,attempt,ledger)
        final_measures(root,ledger)
        report["status"] = "OK"
    except Exception as error:
        if report["start"] is None:
            report["unconfirmed_start"] = dict(local_marker=auth.START.is_file(),retry=False,
                                               approval=g.digest(auth.DECISION),
                                               unused=dict(commands=72,kelly_searches=192,markowitz_searches=96))
        report["blocked"] = {"kind":type(error).__name__,"detail":str(error)[:640]}
        raise
    finally:
        finish(root,report)


def finish(root, report):
    report["commands"] = len(list(root.glob("*_commands/*/before.json")))
    report["last_common"] = {p.stem.removesuffix("_result"):json.loads(p.read_bytes()).get("last_common")
                            for p in root.glob("*_result.json")}
    report["pilot_boundaries"] = {f.stem:json.loads(f.read_bytes())["pilot"]["matched_daily_through"]
                                  for pattern in ("*_early.json","*_pilot.json") for f in root.glob(pattern)}
    g.persist(root/"attempt.json",report)


if __name__=="__main__":
    if len(sys.argv)==1:
        print(g.probe.encode(ready()),end="")
    elif len(sys.argv)==3 and sys.argv[1]=="--execute":
        execute(Path(sys.argv[2]))
    else:
        raise SystemExit("US 2020, check with no arguments")
