"""Одна сборка R27. Поисковая команда только записывается"""
import csv
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parent))
import kelly
from sources import Sources, NOMINAL, R27, METHOD, MODES, Refusal, digest, records, require, select
from test_kelly import tests

HEADERS = {
    "readiness":"signal model origin execution method positions inventory_sha256 forecast_sha256 separate_sha256 once_sha256 interface_status proof_status certificates targets searches new_convergence",
    "certificates":"signal model interp current matrix_sha256 proof_sha256 status",
    "targets":" ".join(kelly.TARGET),
    "issues":"signal model action status reason expected",
    "tests":"case expected observed reason test_status",
}
ERRORS = (ValueError,TypeError,KeyError,IndexError,OSError,ArithmeticError,csv.Error)


def problem(data, t, m, action, exc, expected=0):
    reason = getattr(exc,"reason",str(exc))
    if isinstance(exc,OSError):
        reason = type(exc).__name__
    status = getattr(exc,"status","UNKNOWN" if isinstance(exc,(FileNotFoundError,KeyError)) else "STOP")
    data["issues"].append([t,m,getattr(exc,"action",action),status,reason,expected])
    return status


def accept(source, model, t, data, plans, base):
    key = model,t
    label = model+"_"+t
    nominal = t in source.module.SHORT
    origin = "nominal" if nominal else "synthetic"
    row = [t,model,origin,source.catalog.calendar[t],METHOD[model],"","","","","",
           "UNKNOWN","NOT_RUN",0,0,0,"UNKNOWN"]
    data["readiness"].append(row)
    action = "prepare"
    try:
        packet = source.packet(model,t)
        work = base/label
        plan = kelly.prepare(source.root,packet,work)
        expected = ["forecast.json","holdings.csv","marks.csv","state.csv"]
        require(sorted(p.name for p in (work/"input").iterdir()) == expected and
                {p.name for p in work.iterdir()} == {"input","code"} and
                (work/plan["argv"][4]).is_file() and plan["searches"] == 0,key,action,"stage layout")
        require(plan["modes"] == [[i,c] for i in MODES for c in ("exact","binary64")],
                key,action,"incomplete representation set")
        require(all(digest((work/f).read_bytes()) == sha for f,sha in plan["dependencies"].items()),
                key,action,"dependency mismatch")
        plans[label] = {k:v for k,v in plan.items() if k != "cwd"}
        row[5:11] = [plan["positions"],digest(packet.lock),plan["hashes"]["forecast.json"],
                     plan["matrices"]["separate"],plan["matrices"]["once"],"PASS"]
        action = "verify"
        out = base/("verified_"+label)
        if not nominal:
            require(plan["positions"] == 16,key,action,"empty inventory coverage")
            try:
                kelly.verify(source.root,packet,work/"evidence",out)
            except Refusal as exc:
                require(exc.status == "UNKNOWN" and exc.reason == "no evidence" and not out.exists(),
                        key,action,"unexpected failure without proof")
                row[11] = problem(data,t,model,action,exc,expected=1)
                return
            raise Refusal(key,action,"accepted without proof")

        control = select(source.csv(R27/"inputs/decisions.csv"),model,t)
        require(control["intake"] == "PASS" and plan["positions"] == int(control["positions"]),
                key,action,"handoff positions")
        directory = NOMINAL/"decisions"/label
        for name in kelly.EVIDENCE:
            source.read(directory/name)
        result = kelly.verify(source.root,packet,source.root/directory,out)
        actual = (out/"targets.csv").read_bytes()
        require(actual == source.read(directory/"targets.csv") and result["matrices"] == plan["matrices"]
                and result["certificates"] == 4,key,action,"verified targets or matrices")
        items = records(actual)
        require(len(items) == plan["positions"],key,action,"target keys")
        proofs = json.loads(source.read(directory/"proof.json"))
        for proof in proofs:
            data["certificates"].append([t,model,proof["interp"],proof["current"],
                                         proof["matrix_sha256"],digest(source.module.encode(proof)),"PASS"])
        data["targets"].extend([r[k] for k in kelly.TARGET] for r in items)
        row[11:14] = ["PASS",4,len(items)]
    except ERRORS as exc:
        status = problem(data,t,model,action,exc)
        row[10 if action == "prepare" else 11] = status


def build(root, data, plans):
    sources = Sources(root)
    with tempfile.TemporaryDirectory() as work:
        for t in sources.catalog.calendar:
            for model in METHOD:
                accept(sources,model,t,data,plans,Path(work))
    data["tests"] = tests(root)
    for name,_,_,reason,result in data["tests"]:
        if result != "PASS":
            data["issues"].append(["","",name,"STOP",reason,0])
    if not any(r[-1] == 0 for r in data["issues"]):
        for name,n in (("readiness",24),("targets",70),("certificates",16),("issues",20),("tests",16)):
            require(len(data[name]) == n,name,"coverage","wrong row count")
        for name,n in (("readiness",2),("targets",3),("certificates",4)):
            require(len({tuple(r[:n]) for r in data[name]}) == len(data[name]),name,"coverage","duplicate keys")


def run(root, out):
    out.mkdir()
    data = {name:[] for name in HEADERS}
    plans = {}
    try:
        build(root,data,plans)
    except ERRORS as exc:
        problem(data,"","","build",exc)
    for name, header in HEADERS.items():
        with (out/(name+".csv")).open("x",encoding="utf-8",newline="") as stream:
            writer = csv.writer(stream,lineterminator="\n")
            writer.writerow(header.split())
            writer.writerows(data[name])
    (out/"commands.json").write_text(json.dumps(plans,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    unexpected = [r[3] for r in data["issues"] if not r[-1]]
    status = "STOP" if "STOP" in unexpected else "UNKNOWN" if unexpected else "PASS"
    info = dict(interface_status=status, new_convergence="UNKNOWN",searches=0,trades=0,
                rows={k:len(v) for k,v in data.items()},expected_missing=sum(r[-1] for r in data["issues"]),
                sha256={p.name:digest(p.read_bytes()) for p in sorted(out.iterdir())})
    (out/"result.json").write_text(json.dumps(info,sort_keys=True,indent=2)+"\n",encoding="utf-8")
    print(status,info["rows"],"expected missing",info["expected_missing"])
    return {"PASS":0,"UNKNOWN":3,"STOP":2}[status]


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("run.py ROOT NEW_OUTPUT")
    sys.exit(run(Path(sys.argv[1]),Path(sys.argv[2])))
