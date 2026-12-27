"""Изолированное испытание трех искусственных задач, без рыночных решений"""
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess as sp
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HQ/"r60"))
import bridge

BASE = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
ROLES = {"H":"astra", "B":"astra", "M":"sol_1"}
TRIAL = "R60_SYNTHETIC_01"
REF = "refs/heads/draft/hq-us-r60-integration"
REMOTE = "git@github.com:BolgovAlex/vkr-portfolio-research.git"
MANIFEST = HERE/"probe_inputs.json"
DECISION = HERE/"PROBE_ADMISSION.json"
START = HERE/"PROBE_START.json"
RECORD = HERE/"probe_record"
ENVFILE = HQ/"r60/references/ENV.json"
THREADS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "BLIS_NUM_THREADS",
           "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def encode(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))+"\n"


def write(path, obj):
    with path.open("x", encoding="utf-8") as f:
        f.write(encode(obj))


def git(*args):
    return sp.check_output(["git","--no-replace-objects",*args],cwd=ROOT,text=True).strip()


def inventory(folder):
    pins = {}
    for item in sorted(folder.rglob("*")):
        require(not item.is_symlink() and (item.is_file() or item.is_dir()), "KIND")
        if item.is_file():
            pins[item.relative_to(folder).as_posix()] = digest(item)
    return pins


def control_h(request):
    from copy import deepcopy
    changed = deepcopy(request)
    when = "2020-01-31"
    changed["date"] = changed["forecast"]["signal"] = changed["state"]["signal"] = when
    for row in changed["holdings"] + changed["quotes"]:
        row["signal"] = when
    for row in changed["quotes"]:
        row.update(signal_at_utc=when+"T23:00:00+00:00",next_session="2020-02-03")
    return changed


def case(model):
    folder = HQ/"r60/results"/ROLES[model]/"output"
    job = folder/(model+".json")
    oracle = folder/(model+"_expected.json")
    request = json.loads(job.read_bytes())
    expected = json.loads(oracle.read_bytes())["targets"]
    require((request["op"],request["model"],request["date"]) == ("stage",model,"2019-12-31"), "JOB")
    with (HQ/"r25/inputs/universe.csv").open(newline="",encoding="utf-8") as f:
        market = {r["security_id"] for r in csv.DictReader(f)}
    keys = [r["security_id"] for r in request["holdings"]]
    require(set(expected) == set(keys) and len(expected) == len(keys) >= 16
            and not market.intersection(keys), "SYNTHETIC_KEYS")
    for item in expected.values():
        require(set(item) == {"shares","rule"} and type(item["shares"]) is int and item["shares"] >= 0
                and item["rule"] in ("CELL","HOLD"), "ORACLE")
    pins = {"request":digest(job),"oracle":digest(oracle)}
    if model == "H":
        request = control_h(request)
        new_pin = sha256(bridge.load("astra").kernel.common.encode(request)).hexdigest()
        require(new_pin == "6b66593d41706d2112b06db7f15b5a8b51cdabd18eb6f5f5bfb3fe99f0e374b1", "DATE_CONTROL")
        pins.update(original=pins["request"],request=new_pin)
    return request, expected, pins


def prepare(model, work):
    request, expected, plan = case(model)
    client = bridge.load(ROLES[model]).process
    stage = client(request, work)
    require(stage["status"] == "OK" and stage["cwd"] == ".", "STAGE")
    if model in ("H","B"):
        index = HQ/"r60/results/astra/output/packing.json"
        declared = json.loads(index.read_bytes())["H_date_control" if model == "H" else "B"]
        require(stage == declared["stage"] and declared["date"] == request["date"], "PACKING")
    files = inventory(work)
    listed = dict(stage["files"])
    listed.setdefault("plan.json",files["plan.json"])
    require(files == listed, "FILES")
    command = ["-I","-B","solve.py"] if model == "M" else ["-I","-B","-S","solve.py",files["plan.json"]]
    require(stage["argv"] == command, "ARGV")
    plan.update(argv=command,files=files)
    return plan, client, dict(request,op="verify"), expected


def seal():
    jobs = {}
    for model in ROLES:
        with TemporaryDirectory() as tmp:
            jobs[model] = prepare(model,Path(tmp)/"work")[0]
    return dict(trial=TRIAL,base=BASE,jobs=jobs,code={name:digest(HERE/name) for name in
                ("probe.py","PROBE_PROTOCOL.md","inputs.json")},environment=digest(ENVFILE),
                annual_calls=0,commands=3,searches_per_command=4)


def environment():
    require(all(os.environ.get(k) == "1" for k in THREADS), "THREADS")
    import numpy, scipy, scipy.optimize
    observed = dict(python=platform.python_version(),os=platform.mac_ver()[0],arch=platform.machine(),
                    numpy=numpy.__version__,scipy=scipy.__version__,implementation=platform.python_implementation(),
                    binaries={k:digest(Path(v)) for k,v in
                              {"python":sys.executable,"numpy":numpy._core._multiarray_umath.__file__,
                               "scipy":scipy.optimize._slsqplib.__file__}.items()})
    require(observed == json.loads(ENVFILE.read_bytes())["observed"], "ENV")
    return observed


def lineage(parents, reviewed, previous):
    require(parents == [reviewed] and not previous, "TRIAL_HISTORY")


def permission(sealed, revision):
    approval = json.loads(DECISION.read_bytes())
    require(approval["trial"] == TRIAL and approval["independent"] == "PASS"
            and approval["decision"] == "ONCE_SYNTHETIC_ONLY" and approval["annual_calls"] == 0
            and approval["manifest"] == digest(MANIFEST), "NO_PERMISSION")
    require(MANIFEST.read_text() == encode(sealed), "MANIFEST")
    require(git("rev-parse","--is-shallow-repository") == "false", "SHALLOW_HISTORY")
    lineage(git("show","-s","--format=%P",revision).split(),approval["reviewed"],
            git("log","--full-history","-1","--format=%H",revision,"--",START.relative_to(ROOT).as_posix()))
    require(git("diff","--name-only",revision+"^",revision) == DECISION.relative_to(ROOT).as_posix(), "REVIEW")
    for path in (MANIFEST,DECISION):
        require(git("rev-parse",revision+":"+path.relative_to(ROOT).as_posix()) ==
                git("hash-object",str(path)), "INPUT_LOCK")
    for rel in ("research/hq_reviews/r59","research/hq_reviews/r60/bridge.py",
                "research/hq_reviews/r60/references/ENV.json","research/hq_reviews/r25/inputs/universe.csv"):
        require(git("rev-parse","HEAD:"+rel) == git("rev-parse",BASE+":"+rel), "BASE")


def reviewed(sealed):
    permission(sealed,"HEAD")
    require(not git("status","--porcelain") and not START.exists() and not RECORD.exists(), "NOT_FRESH")
    require(git("symbolic-ref","HEAD") == REF, "BRANCH")


def reserve(sealed):
    reviewed(sealed)
    current = git("rev-parse","HEAD")
    require(git("ls-remote",REMOTE,REF).split()[0] == current, "REMOTE")
    write(START,dict(parent=current,trial=TRIAL,approval=digest(DECISION),nonce=os.urandom(16).hex()))
    git("add",str(START.relative_to(ROOT)))
    git("commit","-qm","R60: занять единственную попытку на трех искусственных входах")
    head = git("rev-parse","HEAD")
    require(git("show","-s","--format=%P",head)==current and
            git("diff","--name-only",current,head)==START.relative_to(ROOT).as_posix(), "START_COMMIT")
    git("push","-q",REMOTE,head+":"+REF)
    require(git("ls-remote",REMOTE,REF).split()[0] == head and not git("status","--porcelain"), "RECEIPT")
    RECORD.mkdir()
    return head


def compare(result, expected):
    if result["status"] in ("UNKNOWN","STOP"):
        require(result.get("issues"), "NO_ISSUES")
        return result
    require(result["status"] == "OK" and result["searches"] == 4, "PROOFS")
    if encode(result["targets"]) != encode(expected):
        return dict(status="STOP",reason="TARGET_MISMATCH",observed=result["targets"],searches=4)
    return result


def before_cutoff():
    require(datetime.now(timezone.utc) < datetime(2026,12,27,23,40,tzinfo=timezone.utc), "CUTOFF")


def position(index, model, job):
    return dict(model=model,order=index,request=job["request"],reserved=4,
                commands_left=3-index,searches_left=4*(3-index))


def invoke(index, model, job, folder):
    with TemporaryDirectory() as tmp:
        work = Path(tmp)/"work"
        require(not work.resolve().is_relative_to(ROOT), "ISOLATION")
        plan, client, verification, oracle = prepare(model,work)
        require(plan == job, "JOB_SEAL")
        env = {k:"1" for k in THREADS}
        before_cutoff()
        write(folder/"before.json",position(index,model,job))
        try:
            proc = sp.run([sys.executable,*plan["argv"]],cwd=work,env=env,capture_output=True,
                          stdin=sp.DEVNULL,timeout=120)
            code = proc.returncode
            logs = dict(stdout=sha256(proc.stdout).hexdigest(),stderr=sha256(proc.stderr).hexdigest())
        except sp.TimeoutExpired:
            code, logs = "TIMEOUT", {}
        except OSError as err:
            code, logs = type(err).__name__, {}
        write(folder/"exit.json",dict(code=code,**logs))
        output = work/("evidence" if model == "M" else "out")
        if output.is_dir() and not output.is_symlink():
            inventory(output)
            shutil.copytree(output,folder/output.name)
        require(all(digest(work/name) == pin for name,pin in plan["files"].items()),"STAGE_CHANGED")
        answer = compare(client(verification,work),oracle)
        if code != 0 and answer["status"] == "OK":
            return dict(status="STOP",reason="BAD_EXIT")
        return answer


def execute():
    before_cutoff()
    observed = environment()
    sealed = seal()
    head = reserve(sealed)
    write(RECORD/"environment.json",observed)
    states = dict.fromkeys(ROLES,"NOT_RUN")
    for index,model in enumerate(ROLES,1):
        folder = RECORD/model
        folder.mkdir()
        try:
            answer = invoke(index,model,sealed["jobs"][model],folder)
        except Exception as err:
            answer = dict(status="STOP",reason=type(err).__name__,detail=str(err) if type(err) is ValueError
                          and str(err).isidentifier() else "INCOMPLETE")
        write(folder/"answer.json",answer)
        states[model] = answer["status"]
        if states[model] != "OK":
            break
    write(RECORD/"summary.json",dict(start=head,states=states,files=inventory(RECORD)))
    print(states)
    return int(set(states.values()) != {"OK"})


def verify_saved():
    report = json.loads((RECORD/"summary.json").read_bytes())
    files = inventory(RECORD)
    del files["summary.json"]
    require(report["files"] == files, "LOCKS")
    opening = json.loads(START.read_bytes())
    require(opening["parent"] == git("rev-parse",report["start"]+"^"), "START_PARENT")
    permission(seal(),opening["parent"])
    require(digest(DECISION) == opening["approval"] and opening["trial"] == TRIAL and
            git("rev-parse",report["start"]+":"+START.relative_to(ROOT).as_posix()) ==
            git("hash-object",str(START)), "START")
    require(json.loads((RECORD/"environment.json").read_bytes()) == json.loads(ENVFILE.read_bytes())["observed"],
            "ENVIRONMENT")
    states = dict.fromkeys(ROLES,"NOT_RUN")
    for index,model in enumerate(ROLES,1):
        folder = RECORD/model
        saved = json.loads((folder/"answer.json").read_bytes())
        states[model] = saved["status"]
        if states[model] in ("STOP","UNKNOWN"):
            require(all(not (RECORD/m).exists() for m in list(ROLES)[index:]), "AFTER_STOP")
            break
        with TemporaryDirectory() as tmp:
            work = Path(tmp)/"work"
            job, client, verification, oracle = prepare(model,work)
            require((folder/"before.json").read_text() == encode(position(index,model,job)), "ORDER")
            require(json.loads((folder/"exit.json").read_bytes())["code"] == 0, "EXIT")
            name = "evidence" if model == "M" else "out"
            shutil.copytree(folder/name,work/name)
            answer = compare(client(verification,work),oracle)
            require(answer["status"] == "OK" and encode(saved) == encode(answer), "PROOF")
    require(states == report["states"],"STATES")
    print("SAVED",states,"new searches 0")


def test():
    ok = {"A":{"rule":"HOLD","shares":3}}
    answer = dict(status="OK",searches=4,targets=ok)
    require(compare(answer,ok) == answer,"CONTROL")
    for bad in ({}, {"A":{"rule":"CELL","shares":3}}, {"A":{"rule":"HOLD","shares":2}}):
        require(compare(answer,bad)["status"] == "STOP","BAD_ORACLE")
    rejected = dict(status="UNKNOWN",issues=[{"key":"X","reason":"NO_PROOF"}])
    require(compare(rejected,ok) == rejected,"REFUSAL")
    try:
        compare(dict(answer,searches=3),ok)
    except ValueError as err:
        require(str(err) == "PROOFS","WRONG_STOP")
    else:
        raise AssertionError
    lineage(["input"],"input","")
    for parents,old in ((["input","first_start"],""),(["input"],"first_start"),(["other"],"")):
        try:
            lineage(parents,"input",old)
        except ValueError as err:
            require(str(err)=="TRIAL_HISTORY","WRONG_HISTORY_STOP")
        else:
            raise AssertionError
    print("PASS comparison and history, searches 0")


if __name__ == "__main__":
    if sys.argv[1:] == ["--execute"]:
        sys.exit(execute())
    elif sys.argv[1:] == ["--verify-saved"]:
        verify_saved()
    elif sys.argv[1:] == ["--test"]:
        test()
    elif sys.argv[1:] == ["--prepare"]:
        write(MANIFEST,seal())
    else:
        sys.exit("STOP select mode")
