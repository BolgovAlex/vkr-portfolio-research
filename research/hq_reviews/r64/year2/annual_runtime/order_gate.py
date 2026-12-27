"""Проверка задания, расхода годового бюджета и ответа одной команды"""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parents[1]
HQ = HERE.parents[1]
sys.path.insert(0,str(HQ/"r61"))
from joint import load as load_decision, probe
from probe import digest, inventory, require

TRIAL = "US_2020_PLAN_CLOSE_3_MIXED_01"
SCHEDULE = HQ/"r59/kit/schedule.json"
LOCK = "5811f3f774ee3fdc92be80b319434a1eb637ec91e572e15f5948edf5833becb6"
ENGINE = "7d1185a39809ec2791d54e9f4d0278521eedc55d586684e7c735ea219dc8102f"
LIMIT = datetime(2026,12,27,23,40,tzinfo=timezone.utc)
DECISION = load_decision()
KELLY = HQ/"r63/results/astra"


def solver_loader(previous):
    """Только новая версия Келли. Вызовы остальных ролей остаются прежними"""
    from importlib.util import module_from_spec, spec_from_file_location

    def load(role, module="adapter"):
        if role != "astra":
            return previous(role,module)
        require(module == "adapter" and digest(HERE/"program.json")==ENGINE, "COMMAND_VERSION")
        hashes = json.loads((HERE/"program.json").read_bytes())["kelly"]
        for name,value in hashes.items():
            require(digest(KELLY/name)==value, "KELLY/"+name)
        spec = spec_from_file_location("mixed_kelly",KELLY/"adapter.py")
        adapter = module_from_spec(spec)
        spec.loader.exec_module(adapter)
        return adapter
    return load


# Оба обработчика решения и аудит используют этот экземпляр bridge в новом процессе
probe.bridge.load = solver_loader(probe.bridge.load)


def schedule():
    require(digest(SCHEDULE)==LOCK, "GRID_VERSION")
    rows = json.loads(SCHEDULE.read_bytes())
    require(rows == probe.bridge.kit.schedule() and len(rows)==72, "GRID")
    return rows


def lock_program(model):
    require(digest((HERE/'program.json'))==ENGINE, "COMMAND_VERSION")
    return json.loads((HERE/'program.json').read_bytes())["jobs"][model]["files"]


def check_ticket(ticket, slot, root):
    key = f'{slot["path"]}/{slot["model"]}/{slot["signal"]}'
    model = slot["model"]
    fields = {"schema","decision_sha256","request_sha256","manifest_sha256","representations",
              "path","slot","model","date","argv","files","task_id","cwd"}
    require(set(ticket)==fields and ticket["schema"]=="R60.1", key+"/SCHEMA")
    require(type(ticket["slot"]) is int and
            (ticket["slot"],ticket["path"],ticket["model"],ticket["date"]) ==
            (slot["slot"],slot["path"],model,slot["signal"]), key+"/SLOT")
    require(ticket["representations"]==list(DECISION.REPRESENTATIONS),key+"/MODES")
    for field in ("decision_sha256","request_sha256","manifest_sha256","task_id"):
        require(re.fullmatch(r"[a-f0-9]{64}",ticket[field]),key+"/"+field)
    require(DECISION.digest({k:ticket[k] for k in fields-{"task_id","cwd"}})==ticket["task_id"],
            key+"/TICKET")
    work = Path(ticket["cwd"])
    require(work.is_absolute() and work.resolve()==work and work.is_dir()
            and root.resolve() in work.parents and probe.ROOT not in work.parents, key+"/ISOLATION")
    files = ticket["files"]
    require(DECISION.digest(files)==ticket["manifest_sha256"] and inventory(work)==files,key+"/FILES")
    template = lock_program(model)
    require(set(files)==set(template),key+"/NAMES")
    for name,value in template.items():
        if name.endswith((".py",".txt")):
            require(files[name]==value,key+"/PROGRAM")
    args = ["-I","-B","solve.py"] if model=="M" else ["-I","-B","-S","solve.py",files["plan.json"]]
    require(ticket["argv"]==args,key+"/ARGV")
    return work


def remaining(index):
    require(type(index) is int and 1<=index<=72, "INDEX")
    markowitz = 24-index//3
    kelly = 72-index-markowitz
    return dict(commands=72-index,kelly_searches=kelly*4,markowitz_searches=markowitz*4)


def persist(file, payload):
    with file.open("x",encoding="utf-8") as f:
        f.write(probe.encode(payload))
        f.flush()
        os.fsync(f.fileno())


def receipt(ticket, code):
    fields = {k:ticket[k] for k in DECISION.RECEIPT_FIELDS}
    if code == 0:
        return dict(status="OK",**fields)
    key = "/".join(str(ticket[k]) for k in ("path","model","date"))
    status = "UNKNOWN" if code in ("TIMEOUT",3) else "STOP"
    return dict(status=status,issues=[dict(key=key+"/execute",reason="EXIT_"+str(code))],**fields)


class Commands:
    """Создается только после подтверждения единственного старта в Git"""
    def __init__(self, path, workspace, record, attempt):
        start_sha = attempt.consume(path)
        require(path in ("nominal","zero"),"PATH")
        require(probe.git("rev-parse","HEAD")==start_sha,"REVISION")
        start = HERE/"ANNUAL_START.json"
        decision = HERE/"annual_runtime/ANNUAL_ADMISSION.json"
        opening = json.loads(start.read_bytes())
        permit = json.loads(decision.read_bytes())
        require(opening["trial"]==permit["trial"]==TRIAL and
                opening["approval"]==digest(decision) and permit["decision"]=="ONE_PAIRED_PATH"
                and permit["annual_calls"]==72 and permit["independent"]=="PASS", "NOT_GRANTED")
        self.grid = [slot for slot in schedule() if slot["path"]==path]
        self.count = 0
        self.workspace = Path(workspace)
        self.record = Path(record)
        self.record.mkdir()
        self.blocked = False

    def __call__(self, ticket):
        require(not self.blocked and self.count < len(self.grid), "STOPPED")
        self.blocked = True
        slot = self.grid[self.count]
        work = check_ticket(ticket,slot,self.workspace)
        require(datetime.now(timezone.utc)<LIMIT,"CLOCK")
        folder = self.record/f'{slot["slot"]:02d}'
        folder.mkdir()
        before = {k:v for k,v in ticket.items() if k!="cwd"}
        persist(folder/"before.json",dict(ticket=before,reserved=4,remaining=remaining(slot["slot"])))
        self.count += 1
        if datetime.now(timezone.utc)>=LIMIT:
            persist(folder/"exit.json",dict(code="CLOCK"))
            return receipt(ticket,"CLOCK")
        try:
            proc = sp.run([sys.executable,*ticket["argv"]],cwd=work,env={k:"1" for k in probe.THREADS},
                          stdin=sp.DEVNULL,capture_output=True,timeout=120)
            code = proc.returncode
            logs = dict(stdout=sha256(proc.stdout).hexdigest(),stderr=sha256(proc.stderr).hexdigest())
        except sp.TimeoutExpired:
            code, logs = "TIMEOUT", {}
        except OSError as err:
            code, logs = type(err).__name__, {}
        persist(folder/"exit.json",dict(code=code,**logs))
        answer = receipt(ticket,code)
        self.blocked = answer["status"]!="OK"
        return answer
