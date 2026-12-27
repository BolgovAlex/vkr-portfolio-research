"""Опись отдельной программы E и C, контроль однократности и запись журнала"""
from datetime import datetime, timezone
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
HQ = HERE.parents[1]
ROOT = HQ.parents[1]
TRIAL = "US_2020_CONTROL_EC_01"
REF = "refs/heads/draft/hq-us-2020-control-ec-01"
REMOTE = "git@github.com:BolgovAlex/vkr-portfolio-research.git"
CUTOFF = datetime(2026,12,27,23,40,tzinfo=timezone.utc)
PROTOCOL = HQ/"r67/CONTROLS_PROTOCOL.md"
MANIFEST = HERE/"program.json"
APPROVAL = HERE/"ADMISSION.json"
START = HERE/"START.json"
RECORD = HERE/"record"
ANNUAL = (("nominal","C"), ("nominal","E"), ("zero","C"), ("zero","E"))


def need(test, key):
    if not test:
        raise ValueError(key)


def now():
    return datetime.now(timezone.utc)


def enabled():
    need(now()<CUTOFF,"TIME_LIMIT")


def git(*args):
    return subprocess.check_output(["git",*args],cwd=ROOT,text=True,timeout=60).strip()


def rel(p):
    return p.relative_to(ROOT).as_posix()


def load(p):
    name = "ec_"+p.parent.name+"_"+p.stem
    sp = spec_from_file_location(name,p)
    mod = module_from_spec(sp)
    sys.modules[name] = mod
    sp.loader.exec_module(mod)
    return mod


def via(r):
    return load(HQ/(r+".py"))


def canonical(obj):
    return json.dumps(obj,ensure_ascii=True,sort_keys=True,separators=(",",":"),allow_nan=False).encode()+b"\n"


def append(f,obj):
    f.write(canonical(obj))
    f.flush()
    os.fsync(f.fileno())


def save(path,obj):
    with path.open("xb") as file:
        append(file,obj)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    need(path.is_file() and not path.is_symlink() and path.resolve()==path,rel(path))
    return sha256(path.read_bytes()).hexdigest()


def sources():
    code = [HERE/name for name in ("gate.py","control.py","report.py","test_gate.py","PROGRAM.md")]
    earlier = [PROTOCOL, HQ/"r69/CONTROLS.md", HQ/"r58/inputs/manifest.csv",
               HQ/"r61/scenario.json", HQ/"r62/inputs/joint_proposals.json",
               HQ/"r64/practice.py", HQ/"r67/control_case.py", HQ/"r69/feed.py",
               HQ/"r69/slices.json", HQ/"r69/results/sol_4/price_rows.json",
               HQ/"r69/results/sol_2/journal.py", HQ/"r69/results/sol_2/experiment.py"]
    for r,roles in ((58,"234"),(59,"2"),(63,"12"),(64,"1234"),(67,"1234"),(69,"234")):
        earlier += [HQ/f"r{r}/results/sol_{n}/adapter.py" for n in roles]
    files = [HQ/"r25"/name for name in (
        "inputs/windows.csv", "inputs/sessions.csv", "inputs/universe.csv",
        "results/sol_1/output/marks.csv", "results/terra_a/closes.csv",
        "results/terra_a/execution.csv", "results/terra_b/final/settlements.csv",
        "results/terra_b/final/coverage.csv", "results/terra_b/final/events.csv")]
    return code+earlier+files


def program():
    return dict(trial=TRIAL,base="1358088f23896d74c70a446abfb5559f983ca302",runtime="CPython 3.13.2",
                paths=ANNUAL,decisions=48,transitions=1008,optimizer=0,
                admission_at_protocol="NOT_GRANTED",files={rel(p):digest(p) for p in sources()})


def validate():
    need(sys.implementation.name=="cpython" and sys.version_info[:3]==(3,13,2) and
         sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"CPYTHON")
    need(MANIFEST.read_bytes()==canonical(program()),"PROGRAM")
    base = read(MANIFEST)["base"]
    need(git("merge-base",base,"HEAD")==base,"ANCESTRY")
    previous = sorted(rel(p) for p in sources() if HQ in p.parents and HERE not in p.parents)
    need(not git("diff","--name-only",base,"HEAD","--",*previous),"CHANGED_MODULE")
    feed = via("r69/feed")
    for path in feed.PATHS:
        need(feed.describe(path)==read(HQ/"r69/slices.json"),"SLICES_"+path)


def admission(revision):
    return dict(trial=TRIAL,status="GRANTED",reviewed=revision,
                program=digest(MANIFEST),protocol=digest(PROTOCOL),
                decisions=48,transitions=1008,optimizer=0,attempts=1)


# Доступ к старту только у проверенной рабочей копии. Для проверки кода эта привязка не нужна
WORKSPACE = "5d9a3e74e1e9be1c5244e3439ce4ce42e6a366aa7c60295d75fd25a4822eb075"


def identity(common,shared):
    return sha256(f"{common}\n{common.stat().st_ino}\n{shared.stat().st_ino}".encode()).hexdigest()


def marker(root,common):
    shared = root.parents[1]/"hq_us_poll"
    need(common==root/".git" and common.resolve()==common and shared.resolve()==shared and
         common.is_dir() and shared.is_dir() and identity(common,shared)==WORKSPACE,"WRONG_WORKSPACE")
    local = shared/TRIAL
    need(not os.path.lexists(local),"CONSUMED_LOCAL")
    return local


def place():
    common = Path(git("rev-parse","--path-format=absolute","--git-common-dir"))
    return marker(ROOT,common)


def consume(local,entry):
    save(local,entry)
    directory = os.open(local.parent,os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def check():
    enabled()
    need(git("symbolic-ref","HEAD")==REF and not git("status","--porcelain"),"BRANCH")
    need(git("rev-parse","--is-shallow-repository")=="false","HISTORY")
    need(not START.exists() and not RECORD.exists() and not git(
        "log","-1","--format=%H","--full-history","HEAD","--",rel(START)),"CONSUMED")
    place()
    head = git("rev-parse","HEAD")
    parent = git("show","-s","--format=%P",head)
    need(len(parent)==40 and git("diff","--name-only",parent,head)==rel(APPROVAL),"REVISION")
    need(APPROVAL.read_bytes()==canonical(admission(parent)),"APPROVAL")
    validate()
    need(git("ls-remote",REMOTE,REF).split()==[head,REF],"REMOTE")
    enabled()
    return head


def occupy():
    head = check()
    local = place()
    entry = dict(trial=TRIAL,approval=digest(APPROVAL),parent=head,utc=now().isoformat(),
                 nonce=os.urandom(16).hex())
    enabled()
    consume(local,entry)
    enabled()
    save(START,entry)
    enabled()
    git("add",rel(START))
    enabled()
    git("commit","-qm","Занять единственную парную попытку E и C")
    mark = git("rev-parse","HEAD")
    need(git("show","-s","--format=%P",mark)==head and
         git("diff","--name-only",head,mark)==rel(START),"START")
    enabled()
    git("push","-q",REMOTE,mark+":"+REF)
    need(git("ls-remote",REMOTE,REF).split()==[mark,REF] and
         not git("status","--porcelain"),"UNCONFIRMED_START")
    enabled()
    return mark
