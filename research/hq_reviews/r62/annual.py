"""Один непрерывный условный опыт. По умолчанию выполняется только проверка готовности"""
from fractions import Fraction
from pathlib import Path
import csv
import json
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import scenario_day as daily
from scenario_day import p, g, b, require, auth

BASE = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
PILOT = g.HQ/"r25/pilot/nominal"
END = "2020-12-30"


def read(file):
    with file.open(newline="",encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ready():
    require(auth.git("merge-base",BASE,"HEAD")==BASE,"BASE")
    anchors = {}
    for number in (59,60,61,62):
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
    for folder in ("r58","r59","r60","r61"):
        name = "research/hq_reviews/"+folder
        require(auth.git("rev-parse","HEAD:"+name)==auth.git("rev-parse",BASE+":"+name),"OLD_TREE")
    require(p.proposals()==json.loads((g.HERE/"inputs/joint_proposals.json").read_bytes()),"PROPOSALS")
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
                keys.append(ticket["task_id"])
    require(keys==[r["ticket"] for r in read(g.HQ/"r61/inputs/first_inputs.csv")],"FIRST_TICKETS")
    return dict(base=BASE,trial=g.TRIAL,protocol=g.digest(auth.PROTOCOL),grid=g.LOCK,plan=p.PIN,
                initial=keys,environment=g.probe.environment(),kits=anchors,solves=0,
                code={name:g.digest(g.HERE/name) for name in
                      ("annual.py","audit_annual.py","evidence.py","annual_tests.py")})


def verify_first_quarter(root):
    count = 0
    for model in "HBM":
        given = [r for r in read(g.HERE/"fixed/daily.csv") if r["model"]==model]
        observed = [r for r in read(root/model/"daily.csv") if r["date"]<="2020-03-31"]
        require(len(observed)==len(given)==63,model+"/QUARTER")
        for a,v in zip(given,observed,strict=True):
            require(v["book"]==model and a["date"]==v["date"],model+"/DATE")
            for name,col in (("nav","nav"),("equity","equity"),("cash","settled"),
                             ("pending","unsettled"),("rights","rights")):
                require(Fraction(v[f"archive_{col}_usd"])*1_000_000==int(a[name]),
                        model+"/"+v["date"]+"/"+name)
            count += 1
        rows = [r for r in read(g.HERE/"fixed/orders.csv") if r["model"]==model]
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


def controls(root, ledger):
    state = json.loads((root/"status.json").read_bytes())
    require(state["canonical_status"]=="OK" and not state["canonical_issues"] and
            state["last_common"]==END and not state.get("next_decision_issues"), "CANONICAL")
    pilot = ledger.compare_pilot(root,PILOT)
    require(pilot["status"]=="OK" and pilot["matched_rows"]==303 and
            pilot["matched_daily_through"]=="2020-02-03","PILOT")
    return dict(pilot=pilot,quarter=verify_first_quarter(root))


def movement(root, path, attempt, ledger):
    records = root/(path+"_commands")
    folder = root/path
    events = root/(path+"_dependencies")
    events.mkdir()
    def save(row):
        filename = row["model"]+"_"+row["key"].replace("/","_")+"_"+row["phase"]+".json"
        g.persist(events/filename,row)
    controller = attempt.begin(path,folder,records)
    data = daily.ScenarioData(path,attempt,save)
    slots = [dict(s,authorization="GRANTED") for s in controller.grid]
    result = ledger.run_path(path,slots,data,controller,folder)
    g.persist(root/(path+"_result.json"),result)
    require(result["status"]=="OK",path+"/INCOMPLETE")
    controls_path = controls(folder,ledger)
    g.persist(root/(path+"_control.json"),controls_path)
    require(len(list(events.glob("*_result.json")))==9,path+"/SCENARIO")
    attempt.complete(controller)
    print(path,result["last_common"],controller.count,flush=True)


def final_measures(root, ledger):
    matched = ledger.compare_paths(root/"nominal",root/"zero")
    g.persist(root/"checks.json",matched)
    require(matched["status"]=="OK" and matched["equal"] and matched["files_compared"]==12,
            "ZERO_CONTROL")
    def files(path):
        return [(row["ticket"]["model"],row["ticket"]["date"],
                 row["ticket"]["request_sha256"],row["ticket"]["files"])
                for f in sorted((root/(path+"_commands")).glob("*/before.json"))
                for row in (json.loads(f.read_bytes()),)]
    def usage(path):
        return [{k:v for k,v in json.loads(file.read_bytes()).items()
                 if k not in ("path","proposal_sha256")} for file in
                sorted((root/(path+"_dependencies")).glob("*_result.json"))]
    nominal,zero = files("nominal"),files("zero")
    require(len(nominal)==36 and nominal==zero,"DECISION_INPUTS")
    require(usage("nominal")==usage("zero"),"SCENARIO_USAGE")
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
    attempt = auth.Attempt()
    report = dict(trial=g.TRIAL,start=attempt.start,status="STOP",annual_risk="UNKNOWN")
    try:
        for path in ("nominal","zero"):
            movement(root,path,attempt,ledger)
        final_measures(root,ledger)
        report["status"] = "OK"
    except Exception as error:
        report["blocked"] = {"kind":type(error).__name__,"detail":str(error)[:640]}
        raise
    finally:
        report["commands"] = len(list(root.glob("*_commands/*/before.json")))
        report["last_common"] = {p.stem:json.loads(p.read_bytes()).get("last_common")
                                for p in root.glob("*_result.json")}
        g.persist(root/"attempt.json",report)


if __name__=="__main__":
    if len(sys.argv)==1:
        print(g.probe.encode(ready()),end="")
    elif len(sys.argv)==3 and sys.argv[1]=="--execute":
        execute(Path(sys.argv[2]))
    else:
        raise SystemExit("US 2020, check with no arguments")
