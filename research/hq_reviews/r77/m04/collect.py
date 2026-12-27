"""Выгрузка завершенной попытки без повторной команды, пользовательских путей и личных данных"""
from pathlib import Path
from hashlib import sha256
import gzip
import json
import re
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
PROGRAM = HQ/"r76/m04"


def read(f):
    return json.loads(f.read_bytes())


def require(ok,key):
    if not ok:
        raise ValueError(key)


def save(path,data):
    raw = json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()+b"\n"
    require(not re.search(rb"/(?:Users|private/tmp|home)/|BEGIN .*PRIVATE KEY|github_pat_|ghp_",raw),
            "PRIVATE")
    if path.suffix==".gz":
        raw = gzip.compress(raw,compresslevel=9,mtime=0)
    with path.open("xb") as file:
        file.write(raw)


def digest(f):
    return sha256(f.read_bytes()).hexdigest()


def source(file):
    report=[]
    for r in read(file):
        if r["kind"]=="quote":
            report.append(dict(phase=r["phase"],security_id=r["source"]["security_id"],
                               source_sha256=r["source_sha256"],scale=r["scale"],
                               nominal_cents=r["nominal_cents"],cents=r["cents"]))
        elif r["kind"] in ("marks","pair_result"):
            report.append(r)
        elif r["kind"]=="offer":
            report.append({k:v for k,v in r.items() if k!="offer"})
        else:
            raise ValueError("PHASE")
    return dict(records=report,source_file_sha256=digest(file))


def snapshot(folder):
    observations = []
    signals = []
    for path in sorted(folder.glob("signal_*")):
        signal = path.name.split("_",1)[1]
        item = dict(signal=signal,prices=source(path/"marks.json"))
        for k in ("before","exit","decision_row","decision_stop"):
            f = path/(k+".json")
            if f.is_file():
                item[k] = read(f)
        signals.append(item)
        if "decision_row" not in item:
            continue
        row=item["decision_row"]
        payload = row["payload"]
        verified = payload["verification"]
        require(verified["evidence"]==payload["packet"]["evidence"],"BINDING")
        for group in (item["before"]["ticket"]["files"],verified["evidence"]):
            for name,expected in group.items():
                target = path/"decision"/name
                require(target.resolve()==target and path in target.parents and digest(target)==expected,name)
        for day in sorted(path.glob("????-??-??")):
            prefix = dict(date=day.name,signal=signal,prices=source(day/"source.json"))
            if (day/"row.json").is_file():
                prefix["record"] = read(day/"row.json")
            observations.append(prefix)
    fixed = {name:read(folder/(name+".json")) for name in
             ("initial","comparison","end","local") if (folder/(name+".json")).is_file()}
    if (folder/"cut.json").is_file():
        fixed["cut_sha256"] = digest(folder/"cut.json")
    return dict(**fixed,signals=signals,observations=observations)


def collect(root,target):
    root=root.resolve(strict=True)
    require(root.is_dir() and not target.exists(),"FOLDERS")
    totals = read(root/"totals.json")
    require(len(totals["entries"])==126,"ENTRY_COUNT")
    target.mkdir()
    for f in sorted(root.iterdir()):
        if f.is_dir():
            require(re.fullmatch(r"[012]_(year|prefix)_[HBM]",f.name),f.name)
            save(target/(f.name+".json.gz"),snapshot(f))
    for f in ("risk.json","totals.json"):
        save(target/f,read(root/f))
    save(target/"lineage.json",dict(files={k:digest(PROGRAM/k) for k in
         ("lock.sha256","DECISION.json","START.json")},input_sha256=digest(root/"totals.json"),
         conditional=True,trial="US_2020_M04_JOINT_01"))
    manifest={f.name:digest(f) for f in sorted(target.iterdir())}
    save(target/"manifest.json",manifest)
    print("SAVED",len(manifest),"records, max bytes",max(f.stat().st_size for f in target.iterdir()))


if __name__=="__main__":
    collect(*map(Path,sys.argv[1:]))
