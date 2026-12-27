"""Проверка принятой части остановленного опыта. Новых решений нет"""
from hashlib import sha256
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import gate as g
import control
from report import balance,save_csv,usd

REVIEW = "51c3cc19f08b4924311f860e85113519403b562b"
ALLOWED = "a8a456286571a032117a8d7cd20df5e8f8e862b2"
MARK = "e71620cb2e1981d7cbadb8a8a145827acf2f0485"
JOURNALS = {
    "C":"d75cee343f086214d6be37b3854759a2f16f1d32054a440016029242174cbcfd",
    "E":"f57ac20928b3bf71a25d78caa6f104c18fa66cb6559e05f52a2ea72b8f4be0f7",
}
SID = "CUSIP.023608102"


def frozen():
    g.need(g.git("merge-base",MARK,"HEAD")==MARK,"ancestry")
    for rev,parent,path in [(MARK,ALLOWED,g.START),(ALLOWED,REVIEW,g.APPROVAL)]:
        g.need(g.git("show","-s","--format=%P",rev)==parent and
               g.git("diff","--name-only",parent,rev)==g.rel(path) and
               g.git("rev-parse",rev+":"+g.rel(path))==g.git("hash-object",str(path)),"lineage")
    g.need(g.MANIFEST.read_bytes()==g.canonical(g.program()) and
           g.git("rev-parse",REVIEW+":"+g.rel(g.MANIFEST))==g.git("hash-object",str(g.MANIFEST)),"program")
    start = g.read(g.START)
    g.need(start["parent"]==ALLOWED and start["approval"]==g.digest(g.APPROVAL)
           and start["trial"]==g.TRIAL and g.APPROVAL.read_bytes()==g.canonical(g.admission(REVIEW)),"start")
    status = g.read(g.RECORD/"status.json")
    g.need(status["trial"]==g.TRIAL and status["start"]==MARK and status["status"]=="STOP" and
           (status["attempts"],status["optimizer"],status["decisions"],status["transitions"])==(1,0,16,315)
           and len(status["steps"])==2 and not list(g.RECORD.glob("zero*")),"stop")
    return status


def verify(out):
    status = frozen()
    api = g.via("r69/results/sol_2/adapter")
    journal = g.via("r69/results/sol_2/journal")
    pins = api.pinned_manifest()
    inventory = []
    for model,n,d,state,step in [("C",12,252,"OK",status["steps"][0]),("E",4,63,"STOP",status["steps"][1])]:
        path,final = control.paths("nominal",model)
        rows = control.unpack(path)
        g.need(sha256(b"".join(map(g.canonical,rows))).hexdigest()==JOURNALS[model],model)
        saved = g.read(final)
        proof = journal._audit_one(pins,model,api.calendar(pins),rows,saved["journal_sha256"])
        decisions = [r for r in rows if r["kind"]=="decision"]
        sessions = [r for r in rows if r["kind"]=="session"]
        g.need(proof["accepted"]==rows[:n+d] and proof["account"]==saved["account"] and
               state==proof["status"]==saved["status"]==step["status"] and
               proof["complete"]==(model=="C") and step["path"]=="nominal" and
               step["model"]==saved["model"]==model and n==len(decisions)==saved["decisions"]==step["decisions"] and
               d==len(sessions)==saved["transitions"]==step["transitions"]==step["accepted"] and
               step["last_close"]==saved["last_common"]==sessions[-1]["date"],model)
        deps = [r["response"]["joint"]["dependency"] for r in sessions if "joint" in r["response"]]
        g.need(saved["dependencies"]==deps and len(deps)==(3 if model=="C" else 0)
               and all(not x["applied"] and not x["quantity"] for x in deps),model)
        final_balance = balance(model,proof["account"])
        inventory.append(dict(model=model,path="nominal",status=state,decisions=n,sessions=d,
                              last_close=saved["last_common"],nav_usd=usd(final_balance["nav_micro"]),
                              orders=sum(len(r["packet"]["orders"]) for r in decisions),
                              filled=sum(bool(o["filled"]) for r in sessions for o in r["response"]["market"]["fills"]),
                              duplicate_path="NOT_STARTED",annual_comparison="UNKNOWN"))
        if model=="C":
            g.need(len(rows)==264 and final_balance["nav_micro"]==100000000000 and not inventory[-1]["orders"],"C")
    packet = decisions[-1]["packet"]
    last = sessions[-1]["response"]
    stop = rows[-1]
    sel = lambda arr: [v for v in arr if v["security_id"]==SID]
    sale, = sel(packet["orders"])
    fill, = sel(last["market"]["fills"])
    g.need(len(rows)==68 and stop["kind"]=="stop" and stop["phase"]=="continuation" and
           proof["issues"]==saved["issues"]==stop["issues"] and
           stop["issues"][0]["key"]=="2020-04-01/"+SID and last["advance"]["unfilled_exits"]==[SID],"boundary")
    g.need(decisions[-1]["date"]=="2020-03-31" and packet["targets"][SID]["shares"]==0 and
           sale["held"]==39 and sale["required_exit"] and sale["change"]==fill["change"]==-39 and
           fill["filled"]==fill["fee_micro"]==0 and fill["release"] is None and
           fill["price_cents"]==6773<6919==sale["limit_cents"] and proof["account"]["stock"][SID]==39,"exit")
    out.mkdir()
    save_csv(out/"status.csv",inventory)
    save_csv(out/"last_balance.csv",[final_balance])
    save_csv(out/"exit.csv",[dict(security_id=SID,signal=decisions[-1]["date"],execution=stop["date"],
                                  mark_cents=decisions[-1]["response"]["source"]["marks_cents"][SID],
                                  retained=39,submitted=sale["change"],limit_cents=sale["limit_cents"],
                                  close_cents=fill["price_cents"],filled=0,fee_micro=0,continuation="STOP")])
    print("MATCH nominal C 12/252 and E 4/63 through STOP, zero NOT_STARTED. 0 new decisions")


if __name__=="__main__":
    verify(Path(sys.argv[1]))
