"""Опись трех переносимых задач. Не выполняет команды поиска"""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r34.boundary import prepare
from research.hq_reviews.r34.results.astra import preflight
from research.hq_reviews.r36.cash import ROOT, X, LAST, digest, rows, index, require, emit

SOURCE = X/"r34/results/astra/output"


def build(model,directory):
    slot,_,bound = prepare(model)
    key = slot["slot"]
    jobs = index(rows(SOURCE/"jobs.csv"),("slot",))
    job = jobs[key,]
    expected = json.loads((ROOT/SOURCE/"commands.json").read_bytes())[key]
    receipt = preflight.stage(ROOT,slot,bound,directory)
    require(receipt["status"]=="PASS" and receipt["step"]=="PREPARED" and
            receipt["authorization"]=="NOT_GRANTED" and receipt["searches"]==0 and
            receipt["issued"] is False and receipt["submission"]=="STOP" and
            receipt["proof_status"]=="UNKNOWN" and receipt["description"]==expected and
            expected["executed"] is False and expected["authorization"]=="NOT_GRANTED",model,"stage")
    require(receipt["model"]==model and receipt["signal"]==LAST and key==str(7+"HBM".index(model)),key)
    for k in ("slot","model","signal","packet_lock_sha256","command_sha256","snapshot_sha256"):
        require(receipt[k]==job[k],model,k)
    hashes = expected["input_sha256"]
    require(set(hashes)=={"holdings.csv","marks.csv","state.csv","forecast.json"},model,"inputs")
    files = {**expected["files_sha256"],**{"input/"+k:v for k,v in hashes.items()}}
    paths = sorted(directory.rglob("*"))
    require(not any(p.is_symlink() for p in paths) and
            {p.relative_to(directory).as_posix() for p in paths if p.is_file()}==files.keys(),model,"files")
    manifest = []
    for path,sha in sorted(files.items()):
        raw = (directory/path).read_bytes()
        require(digest(raw)==sha,model,path)
        if path.startswith("input/"):
            require(raw==bound.packet.files[path[6:]],model,"packet",path)
        manifest.append(dict(slot=key,model=model,path=path,size=len(raw),sha256=sha))
    job_ref = {k:job[k] for k in ("slot","model","signal","packet_lock_sha256","command_sha256","snapshot_sha256")}
    job_ref["workspace_sha256"] = digest(preflight.encode(files))
    return job_ref,manifest


def run(out):
    jobs,manifest = [],[]
    with tempfile.TemporaryDirectory() as work:
        for model in "HBM":
            job,files = build(model,Path(work)/model)
            require(len(files)==(15 if model=="M" else 12),model)
            jobs.append(job)
            manifest.extend(files)
    emit(out/"workspaces.csv",manifest)
    attempt = dict(attempt_id="US_20200228_DECISION_ONLY_01",scope="PREPARATION_ONLY",
                   authorization="NOT_GRANTED",submission="STOP",records=[],jobs=jobs,
                   available_searches=0,proposed_maximum=dict(calls=3,kelly=8,markowitz=4,retries=0))
    (out/"attempt.json").write_bytes((json.dumps(attempt,indent=2,sort_keys=True)+"\n").encode())
    print("MATCH 3 staged workspaces, 39 files, 0 searches, 0 orders issued, NOT_GRANTED")


if __name__=="__main__":
    run(Path(sys.argv[1]))
