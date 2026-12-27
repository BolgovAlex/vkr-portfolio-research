"""Одна попытка в общей ветке, повтор из старого клона не принимается"""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import order_gate as g
from probe import git, ROOT, require, digest, REMOTE

REF = "refs/heads/draft/hq-us-annual-plan-3-mixed-01"
START = g.HERE/"ANNUAL_START.json"
DECISION = g.HERE/"annual_runtime/ANNUAL_ADMISSION.json"
PROTOCOL = g.HERE.parent/"ANNUAL_V2.md"
SCENARIO = g.HQ/"r61/scenario.json"
LATEST = g.LIMIT-timedelta(minutes=150)


def rel(file):
    return file.relative_to(ROOT).as_posix()


def validate(grant, reviewed):
    require(grant["trial"]==g.TRIAL and grant["decision"]=="ONE_PAIRED_PATH"
        and grant["annual_calls"]==72 and grant["independent"]=="PASS"
        and grant["application"]=="PLAN_CLOSE_3", "NOT_GRANTED")
    require(re.fullmatch("[0-9a-f]{40}",reviewed) and grant["reviewed"]==reviewed,"SCOPE")
    require(re.fullmatch("[0-9a-f]{64}",grant.get("single_use","")),"SINGLE_USE")
    require(grant["protocol"]==digest(PROTOCOL)=="e461f581874ec1238fc07cadeee104f22628de0cc14df35da0299d1fa0630ef0"
        and grant["original"]==digest(g.HQ/"r62/ANNUAL_PROTOCOL.md") and grant["scenario"]==digest(SCENARIO)
        and grant["environment"]==digest(g.probe.ENVFILE) and grant["schedule"]==g.LOCK
        and grant["commands"]==g.ENGINE, "TERMS")


def gate():
    require(datetime.now(timezone.utc)<=LATEST,"TOO_LATE")
    require(git("symbolic-ref","HEAD")==REF and not git("status","--porcelain"), "WORKTREE")
    require(git("rev-parse","--is-shallow-repository")=="false", "SHALLOW_HISTORY")
    grant = json.loads(DECISION.read_bytes())
    head = git("rev-parse","HEAD")
    validate(grant,git("show","-s","--format=%P",head))
    require(git("diff","--name-only",grant["reviewed"],head)==rel(DECISION) and
            git("rev-parse",head+":"+rel(DECISION))==git("hash-object",str(DECISION)), "APPROVAL")
    require(not START.exists() and not git("log","--full-history","-1","--format=%H",head,
            "--",rel(START)), "CONSUMED")
    g.schedule()
    for model in "HBM":
        g.lock_program(model)
    g.probe.environment()
    require(git("ls-remote",REMOTE,REF).split()==[head,REF],"REMOTE")
    return head


def consume_local():
    """Один случайный файл только исходного рабочего клона, вне опубликованных данных"""
    grant = json.loads(DECISION.read_bytes())
    folder = Path(git("rev-parse","--absolute-git-dir"))
    proof = folder/(g.TRIAL+".once")
    require(proof.is_file() and not proof.is_symlink() and proof.stat().st_nlink==1 and
            proof.stat().st_size==32 and digest(proof)==grant["single_use"],"CONSUMED")
    proof.unlink()
    fd = os.open(folder,os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def reserve():
    parent = gate()
    now = datetime.now(timezone.utc)
    require(now <= LATEST,"TOO_LATE")
    consume_local()
    g.persist(START,dict(parent=parent,trial=g.TRIAL,approval=digest(DECISION),
                         nonce=os.urandom(16).hex(),utc=now.isoformat()))
    git("add",rel(START))
    git("commit","-qm","Занять единственную парную попытку США 2020 по опубликованному допуску")
    head = git("rev-parse","HEAD")
    require(git("show","-s","--format=%P",head)==parent and
            git("diff","--name-only",parent,head)==rel(START),"START_COMMIT")
    git("push","-q",REMOTE,head+":"+REF)
    require(git("ls-remote",REMOTE,REF).split()==[head,REF] and
            not git("status","--porcelain"),"UNCONFIRMED_START")
    require(datetime.now(timezone.utc)<=LATEST,"TOO_LATE")
    return head


class Attempt:
    """Сначала один полный nominal, при отказе следующий путь не начинается"""
    def __init__(self):
        self.start = reserve()
        self.pending = ["nominal","zero"]
        self.active = None

    def begin(self, path, workspace, record):
        require(self.active is None and self.pending and self.pending[0]==path, "PATH_SEQUENCE")
        self.pending.pop(0)
        self.active = "STOP"
        self.active = g.Commands(path,workspace,record,self)
        return self.active

    def consume(self, path):
        require(self.active=="STOP" and
                ((path=="nominal" and self.pending==["zero"]) or
                 (path=="zero" and not self.pending)), "SPENT")
        self.active = "RESERVED"
        return self.start

    def complete(self, controller):
        require(controller is self.active and not controller.blocked and controller.count==36, "INCOMPLETE")
        self.active = None
