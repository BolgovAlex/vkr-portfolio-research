"""Проверка опубликованных свидетельств без поиска и новых торговых путей"""
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0,str(Path(__file__).resolve().parent))
import annual
from annual import p,g,b,auth,require
import evidence


def read(path):
    return json.loads(path.read_bytes())


def ancestry(record):
    first = read(auth.START)
    grant = read(auth.DECISION)
    start = record["start"]
    require(grant["manifest"]==g.digest(g.HERE/"annual_inputs.json"),"INPUT_RECEIPT")
    require(record["trial"]==first["trial"]==g.TRIAL and first["approval"]==g.digest(auth.DECISION),
            "TRIAL")
    require(auth.git("show","-s","--format=%P",start)==first["parent"] and
            auth.git("diff","--name-only",first["parent"],start)==auth.rel(auth.START),"START")
    auth.validate(grant,auth.git("show","-s","--format=%P",first["parent"]))
    require(auth.git("diff","--name-only",grant["reviewed"],first["parent"])==auth.rel(auth.DECISION),
            "DECISION")
    for f in (auth.START,auth.DECISION, g.HERE/"annual_inputs.json"):
        require(auth.git("rev-parse",start+":"+auth.rel(f))==auth.git("hash-object",str(f)),"ADMISSION")
    require(not auth.git("log","--full-history","-1","--format=%H",first["parent"],"--",
                         auth.rel(auth.START)),"REUSE")


def commands(root, grid, ledger):
    keys = sorted(root.glob("*_commands/*/before.json"))
    require(len(keys)==read(root/"attempt.json")["commands"]<=72,"BUDGET")
    require(keys==[root/(s["path"]+"_commands")/f'{s["slot"]:02d}'/"before.json"
                   for s in grid[:len(keys)]],"COMMAND_ORDER")
    verified = {}
    for path in ("nominal","zero"):
        file = root/path/"journal.jsonl"
        if not file.exists():
            continue
        jobs = {}
        for entry in ledger.components().journal.read_journal(file):
            kind,n = entry["kind"],entry["slot"]
            if kind not in ("decision_ticket","decision_verified"):
                continue
            require(type(n) is int and 1<=n<=72 and grid[n-1]["path"]==path,"SLOT")
            if kind=="decision_ticket":
                require(n not in jobs,"DUPLICATE")
                jobs[n] = entry
                continue
            slot = grid[n-1]
            record = read(keys[n-1])
            job = jobs[n]
            ticket = job["ticket"]
            work = root/path/"tasks"/f'{n:02d}-{slot["model"]}-{slot["signal"]}'
            require(record["ticket"]=={k:v for k,v in ticket.items() if k!="cwd"} and
                    ticket["cwd"]=="ANNUAL_WORK/"+work.relative_to(root).as_posix(), "PORTABLE")
            require(ticket["request_sha256"]==g.DECISION.digest(job["stage"]) and
                    ticket["decision_sha256"]==g.DECISION.digest(job["request"]), "HASH")
            require(entry["task_id"]==ticket["task_id"]==g.DECISION.digest(
                {k:v for k,v in ticket.items() if k not in ("task_id","cwd")}),"RECORD")
            require(read(keys[n-1].with_name("exit.json"))["code"]==0 and n not in verified,"EXIT")
            solver = b.load("sol_1" if slot["model"]=="M" else "astra").process
            reply = solver(dict(job["stage"],op="verify"),work)
            require(reply["status"]=="OK" and reply["searches"]==4 and
                    g.probe.encode(reply)==g.probe.encode(entry["verification"]), "VERIFICATION")
            verified[n] = ticket["task_id"]
    for i,key in enumerate(keys,1):
        row = read(key)
        require(row["reserved"]==4 and row["remaining"]==g.remaining(i)
                and row["ticket"]["slot"]==i,"CHARGED")
    require(set(verified)==set(range(1,1+len(verified))) and len(keys)-len(verified)<=1,"STOP")
    return len(verified)


def accounts(folder, path, grid, ledger):
    used = ledger.components()
    state = read(folder/"status.json")
    days = {d for s in grid for d in s["days"]}
    current = {model:used.walk.empty_account(model,grid[0]["signal"]) for model in "HBM"}
    decisions,quotes = {},{}
    count = Counter()
    for entry in used.journal.read_journal(folder/"journal.jsonl"):
        kind = entry["kind"]
        if kind not in ("decision","session"):
            continue
        model,stamp = entry["model"],entry["date"]
        request,reply = entry["request"],entry["response"]
        key = "/".join((path,model,stamp,kind))
        require(entry["path"]==path and request["account"]==current[model] and
                request["date"]==stamp and request["model"]==model and request["op"]==kind,key)
        count[kind] += 1
        if kind=="decision":
            packet = used.walk.checked_packet(reply,current[model],key)
            require(packet==entry["packet"] and entry["packet_sha256"]==p.fingerprint(packet),key)
            decisions[model,stamp] = entry["next_session"],packet["orders"]
        else:
            day,orders = decisions[model,request["signal"]]
            require(request["orders"]==(orders if stamp==day else []),key)
            shared = quotes.setdefault(stamp,{})
            current[model],prices = used.walk.checked_session(request,reply,shared,days,max(days),key)
            shared.update(prices)
    if state["status"]=="OK":
        require(count=={"decision":36,"session":756} and state["accounts"]==current,"FINISH")
    return dict(count)


def audit(pack):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)/"work"
        evidence.restore(pack,root)
        record = read(root/"attempt.json")
        ancestry(record)
        grid,ledger = g.schedule(),p.role("sol_2")
        proofs = commands(root,grid,ledger)
        counts = {}
        for path in ("nominal","zero"):
            folder = root/path
            if (folder/"status.json").exists():
                counts[path] = accounts(folder,path,grid,ledger)
                state = read(folder/"status.json")
                raw = read(root/(path+"_result.json"))
                require(all(k in state and state[k]==v for k,v in raw.items()) and
                        set(raw)|{"path","canonical_status","canonical_issues","files_sha256"}==set(state) and
                        state["path"]==path and record["last_common"][path]==state["last_common"],"RESULT")
                if state["last_common"]:
                    boundary = annual.dependencies(root,path,ledger,state["last_common"])
                    require(boundary==read(root/(path+"_boundary.json")),"DEPENDENCY")
                early = root/(path+"_early.json")
                final = root/(path+"_pilot.json")
                if early.exists() or record["status"]=="OK":
                    require(annual.early_pilot(folder,ledger)==read(early),"EARLY_REPORT")
                if final.exists() or record["status"]=="OK":
                    require(annual.pilot_report(folder,ledger)==read(final),"PILOT_REPORT")
                if record["status"]=="OK":
                    require(state["status"]=="OK" and read(early)==read(final),"PATH_STATUS")
        if record["status"]=="OK":
            require(proofs==72 and len(counts)==2,"COMPLETE")
            for path in counts:
                require(annual.controls(root/path,ledger)==read(root/(path+"_control.json")),"PREFIX")
            matched = ledger.compare_paths(root/"nominal",root/"zero")
            require(matched==read(root/"checks.json"),"CHECKS")
            annual.paired_checks(root,matched)
            measures = p.role("sol_1").measure(root/"nominal",annual.END)
            require(measures["status"]=="OK" and measures==read(root/"measures.json"),"METRICS")
        else:
            require(record["status"] in ("STOP","UNKNOWN"),"STATUS")
        print("MATCH",record["status"],"commands",record["commands"],"proofs",proofs,counts)


if __name__=="__main__":
    audit(Path(sys.argv[1]))
