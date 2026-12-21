"""Один совместный повтор пяти ролей из чистой копии, без запуска портфелей"""
from pathlib import Path
import hashlib
import json
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ROLES = HERE.parent/"r25/results"
EXPECTED = {"terra_a":("",0),"terra_b":("final",0),"sol_1":("output",1),"sol_2":("output",0),"astra":("",0)}


def original_inputs(src,dest):
    # Sol 2 сверяет и байты задания, дорожной карты и правил на момент выдачи
    spec = json.loads((src/"input_pins.json").read_text())
    rev = spec["assignment_commit"]
    if rev!="9e22a7e13173ae7b35980c4b300721d85ccf4cf2":
        raise ValueError("assignment")
    for group in ("grid","markets","reference","pilot","rules"):
        for item in spec[group]:
            name = item["path"]
            data = (subprocess.check_output(["git","show",rev+":"+name],cwd=ROOT)
                    if group=="rules" else (ROOT/name).read_bytes())
            if hashlib.sha256(data).hexdigest()!=item["sha256"]:
                raise ValueError(group,name)
            path = dest/name
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(data)
    return dest


def run(name,py,work):
    folder,code = EXPECTED[name]
    src = ROLES/name
    out = work/name
    root = original_inputs(src,work/"assignment") if name=="sol_2" else ROOT
    result = subprocess.run([py,"-I","-B",src/"run.py",root,out],cwd=ROOT,
                            capture_output=True,text=True)
    if result.returncode!=code:
        raise RuntimeError(name,result.returncode,result.stdout[-400:],result.stderr[-400:])
    files = {f.relative_to(out) for f in out.rglob("*") if f.is_file()}
    if folder:
        expected = {f.relative_to(src/folder) for f in (src/folder).rglob("*") if f.is_file()}
    elif name=="terra_a":
        expected = {Path(x) for x in ("closes.csv","execution.csv","issues.csv","r21_checks.csv",
                                       "pilot_checks.csv","input_hashes.json","summary.json")}
    else:
        expected = {Path(x) for x in ("balances.csv","checks.csv","forecasts.csv","intervals.csv",
                                       "issues.csv","matrices.csv","result.json")}
        expected.update(f.relative_to(src) for f in (src/"matrices").glob("*.csv"))
    if files!=expected:
        raise ValueError(name,"coverage",sorted(files^expected))
    for f in sorted(files):
        if (src/folder/f).read_bytes()!=(out/f).read_bytes():
            raise ValueError(name,"difference",f)
    print(name,"exit",code,"matched",len(files),flush=True)
    if name=="terra_b":
        repeats = work/"source_repeats"
        subprocess.run([py,"-I","-B",src/"check_source_repeats.py",ROOT,repeats],
                       cwd=ROOT,check=True,stdout=subprocess.DEVNULL)
        capture = lambda path:{f.name:f.read_bytes() for f in path.iterdir() if f.is_file()}
        if capture(repeats)!=capture(src/"review_addendum"):
            raise ValueError(name,"repeat diagnostics")
        print("terra_b repeated events matched",flush=True)


if __name__=="__main__":
    for py in sys.argv[1:]:
        subprocess.run([py,"-I","-B","-c","import sys,pyarrow; print(sys.version.split()[0],pyarrow.__version__)"],check=True)
    old,new = sys.argv[1:]
    with tempfile.TemporaryDirectory() as temp:
        for name in EXPECTED:
            run(name,old if name in ("sol_1","terra_b") else new,Path(temp))
