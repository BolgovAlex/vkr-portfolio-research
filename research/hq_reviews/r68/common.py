"""Входы R68 из принятого журнала. Здесь нет оптимизатора и решений о сделках"""
from csv import DictReader, DictWriter
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[2]
YEAR = HERE.parent/"r67/year3"
ARCHIVE = YEAR/"record"
SOURCE = "fba6f05fbe67b1d51834559d9e3a492edd50eb5a"
START = "2019-12-31"
MODELS = "HBM"


def require(ok, key):
    if not ok:
        raise ValueError(key)


def write(folder, name, rows):
    with (folder/(name+".csv")).open("x", encoding="utf-8", newline="") as out:
        writer=DictWriter(out,fieldnames=list(rows[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def archived(name, index):
    entry = index[name]
    parts = sorted(ARCHIVE.glob(entry["stored_as"]+"*"))
    raw = b"".join(v.read_bytes() for v in parts)
    require(len(parts)==int(entry["parts"]) and len(raw)==int(entry["length"])
            and sha256(raw).hexdigest()==entry["published"],name)
    return raw


def daily(m, a, flow):
    positions = a["stock"]
    stock = sum(q*a["marks_cents"][s]*10000 for s,q in positions.items())
    pending = sum(p["amount_micro"] for p in a["unsettled"])
    rights = sum(p["amount_micro"] for p in a["rights"])
    require(a["nav_micro"]==stock+a["cash_micro"]+pending+rights, (m,a["date"]))
    return dict(model=m,date=a["date"],cash_micro=a["cash_micro"],stock_micro=stock,
                pending_micro=pending,rights_micro=rights,nav_micro=a["nav_micro"],
                **{f:flow.get(f) for f in ("price_micro","earned_micro","paid_micro","cost_micro","turnover_micro")})


def sample(folder):
    with (ARCHIVE/"files.csv").open(encoding="utf-8",newline="") as f:
        index = {v["file"]:v for v in DictReader(f)}
    require(json.loads(archived("attempt.json",index))["status"]=="OK","trial")
    require(json.loads(archived("checks.json",index))["equal"],"paired")
    accounts, lots, orders, receipts, decisions = [], [], [], [], []
    last, reserved = {}, {}
    for raw in archived("nominal/journal.jsonl",index).splitlines():
        row=json.loads(raw)
        if row["kind"] not in ("session","decision"):
            continue
        model, signal, day = row["model"],row["request"]["signal"] if row["kind"]=="session" else row["date"],row["date"]
        before = row["request"]["account"]
        if model not in last:
            require(row["kind"]=="decision" and day==START and before["nav_micro"]==100000000000,model)
            accounts.append(daily(model,before,{}))
            last[model]=before
        require(last[model]==before,(model,day,"opening"))
        if row["kind"]=="decision":
            key=(model,signal)
            packet=row["packet"]
            require(key not in reserved,key)
            reserved[key]=packet["orders"]
            decisions.append(dict(model=model,signal=signal,execution=row["next_session"],
                                  reserve_micro=packet["reserve_micro"],lines=len(packet["orders"])))
            continue
        reply=row["response"]
        new=reply["advance"]["account"]
        require(new["date"]==day and model==new["model"],(model,day))
        accounts.append(daily(model,new,reply["advance"]))
        last[model]=new
        fills=reply["market"]["fills"]
        requests=row["request"]["orders"]
        require(requests==reserved.pop((model,signal),[]) and len(fills)==len(requests),(model,day,"orders"))
        submitted={o["security_id"]:o for o in requests}
        require(len(fills)==len(submitted)==len({r["security_id"] for r in fills}),(model,day,"keys"))
        for hit in fills:
            sid=hit["security_id"]
            order=submitted[sid]
            require(order["change"]==hit["change"] and order["required_exit"]==hit["required_exit"],sid)
            orders.append(dict(model=model,signal=signal,execution=day,security_id=sid,
                               held=order["held"],sent=hit["change"],filled=hit["filled"],
                               limit_cents=order["limit_cents"],close_cents=hit["price_cents"],
                               fee_micro=hit["fee_micro"],release=hit["release"],required_exit=hit["required_exit"]))
        for sid in sorted(before["stock"].keys()|new["stock"].keys()):
            lots.append(dict(model=model,date=day,security_id=sid,prior=before["stock"].get(sid,0),
                             current=new["stock"].get(sid,0),prior_cents=before["marks_cents"].get(sid),
                             close_cents=reply["market"]["prices_cents"][sid]))
        for field in ("earned","paid"):
            for event in reply["income"][field]:
                sid=event["security_id"]
                receipts.append(dict(model=model,date=day,kind=field,security_id=sid,
                                     prior=before["stock"].get(sid,0),origin=event["origin"],
                                     planned=event["planned"],amount_micro=event["amount_micro"]))
    require(not reserved and len(accounts)==759 and len(decisions)==36 and len(orders)==431,"coverage")
    require(sum(o["filled"]!=0 for o in orders)==409 and set(last)==set(MODELS),"fills")
    for p,records in (("accounts",accounts),("lots",lots),("orders",orders),
                      ("dividends",receipts),("batches",decisions)):
        write(folder,p,records)


def starts(folder):
    # Ровно тот порядок стартов, который использован в M07, без вызова старого расчета
    import numpy as np
    require(np.__version__=="2.3.5", "NumPy")
    for n in (11,12):
        data=[]
        for length in (6,3,12):
            if length>n:
                continue
            rng=np.random.default_rng(1729)
            draws=rng.integers(0,n,size=(10000,(n+length-1)//length))
            for k,indices in enumerate(draws):
                data.append(dict(block=length,draw=k,starts=" ".join(map(str,indices))))
        write(folder,f"starts_{n}",data)


def generate(folder):
    folder.mkdir()
    sample(folder)
    starts(folder)
    relevant = [ARCHIVE/"files.csv",YEAR/"ANNUAL_RESULT.md",ARCHIVE/"record/measures.json",
                ARCHIVE/"record/nominal_boundary.json",HERE/"DIAGNOSTICS.md",HERE/"common.py",
                BASE/"research/stage_close/s01/README.md",BASE/"tools/s09/m07_development.py",
                BASE/"tools/s05_final/run.py"]
    manifest=dict(annual=SOURCE,protocol="96fbd5059af297d08d8ef3c5499faa0d4d0febee",inputs={
        str(path.relative_to(BASE)):sha256(path.read_bytes()).hexdigest() for path in relevant},
        files={f.name:sha256(f.read_bytes()).hexdigest() for f in sorted(folder.glob("*.csv"))})
    (folder/"manifest.json").write_text(json.dumps(manifest,indent=2,sort_keys=True)+"\n",encoding="utf-8")


if __name__=="__main__":
    generate(Path(sys.argv[1]))
