"""Предварительные условия запуска. Без отдельного решения расчет закрыт"""
from datetime import timedelta
import json
import os
from pathlib import Path
import re
import sys
from frames_common import HQ, require, g, pair
from preflight import verify

sys.path.insert(0,str(HQ/"r75/m04_runtime"))
import timing
from sequence import CALENDAR, PIN, calendar

ID = "US_2020_M04_JOINT_01"
REF = "refs/heads/draft/hq-us-m04-joint-once"
REMOTE = "git@github.com:BolgovAlex/vkr-portfolio-research.git"
HERE = Path(__file__).resolve().parent
REPO = HQ.parents[1]
GRANT = HERE/"DECISION.json"
START = HERE/"START.json"
PLAN = HQ/"r74/M04_PROTOCOL.md"
PREPARATION = HQ/"r74/M04_PREPARATION.md"
git, digest = g.probe.git, g.probe.digest


def name(path):
    return path.relative_to(REPO).as_posix()


def validate(grant, reviewed):
    expected = dict(project=ID, reviewed=reviewed, limit_seconds=6000, slot_seconds=120,
                    until_utc="2026-12-27T23:40:00+00:00", regimes=[0,1,2], prefix=18,
                    full=108, fee_bp=3, application=pair.SCENARIO, mode="ONE_ATTEMPT",
                    protocol=digest(PLAN), preparation=digest(PREPARATION), calendar=PIN,
                    source_lock=digest(HERE/"lock.sha256"), commands=g.ENGINE,
                    assumptions=pair.PIN, environment=digest(g.probe.ENVFILE))
    require(re.fullmatch(r"[a-f0-9]{40}",reviewed)
            and re.fullmatch(r"[a-f0-9]{64}",grant["single_use"]) and
            grant["independent_review"].strip() and grant["status"]=="GRANTED"
            and grant==dict(**expected, single_use=grant["single_use"],status="GRANTED",
                            independent_review=grant["independent_review"]),"TERMS")


def start_once(output):
    require(not output.exists() and not output.is_symlink() and output.is_absolute()
            and output==output.resolve() and REPO not in output.parents
            and output.parent.is_dir(), "OUTPUT")
    require(timing.now()<=timing.LIMIT-timedelta(hours=2), "START_WINDOW")
    require(GRANT.is_file() and not GRANT.is_symlink(), "NOT_GRANTED")
    require(git("symbolic-ref","HEAD")==REF and not git("status","--porcelain")
            and git("rev-parse","--is-shallow-repository")=="false","WORKTREE")
    parent = git("rev-parse","HEAD")
    previous = git("show","-s","--format=%P",parent)
    info = json.loads(GRANT.read_bytes())
    validate(info,previous)
    require(git("diff","--name-only",previous,parent)==name(GRANT)
            and git("rev-parse",parent+":"+name(GRANT))==git("hash-object",str(GRANT)),
            "SCOPE_CHANGED")
    require(not START.exists() and not START.is_symlink() and
            not git("log","--full-history","-1","--format=%H",parent,"--",name(START)), "CONSUMED")
    require(len(calendar(CALENDAR.read_bytes()))==126,"SCHEDULE")
    require(git("ls-remote",REMOTE,REF).split()==[parent,REF],"REMOTE")
    verify()
    require(not git("status","--porcelain") and parent==git("rev-parse","HEAD"),"PREFLIGHT")
    proof = Path(git("rev-parse","--absolute-git-dir"))/(ID+".once")
    require(proof.is_file() and not proof.is_symlink() and proof.stat().st_nlink==1 and
            proof.stat().st_size==32 and digest(proof)==info["single_use"],"CONSUMED")
    clock = timing.begin()
    proof.unlink()
    fd=os.open(proof.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    g.persist(START,dict(project=ID,approval=digest(GRANT),parent=parent,
                         utc=clock.wall.isoformat(),nonce=os.urandom(16).hex()))
    git("add",name(START))
    git("commit","-qm","М04 США. Занять единственную попытку трех режимов")
    started = git("rev-parse","HEAD")
    require(git("show","-s","--format=%P",started)==parent and
            git("diff","--name-only",parent,started)==name(START), "START_SCOPE")
    git("push","-q",REMOTE,"HEAD:"+REF)
    require(git("ls-remote",REMOTE,REF).split()==[started,REF]
            and not git("status","--porcelain"),"UNCONFIRMED_START")
    require(timing.now()<=timing.LIMIT-timedelta(hours=2),"NO_TIME_AFTER_START")
    return started, clock
